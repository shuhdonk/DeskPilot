"""Main-chat workflow access. Only the desktop pump mutates the workflow manager."""
from concurrent.futures import ThreadPoolExecutor
import json
import time
import turns
import threading
import deskpilot as app

MODES=("Manual","Ask first","Automatic")


def schema(manager,project):
    cfg=manager.prefs
    if cfg["mode"]=="Manual":
        return []
    from workflows import PRESETS,ROLES
    preferred=cfg["projects"].get(project,"")
    description=("Optional teams for complex tasks. List available models and teams, inspect or recommend a preset, "
        "run a named team or temporary steps, or save a new team. Runs begin after this turn. "
        "Built-ins: "+", ".join(PRESETS)+".")
    if cfg["mode"]=="Ask first":
        description+=" For a requested launch, call run directly. DeskPilot asks for approval once. A chat proposal alone does not queue a run. After a decline, do not retry."
    if preferred:
        description+=" Project preference: "+preferred+"."
    step=dict(type="object",properties=dict(role=dict(type="string",enum=list(ROLES)),
        model=dict(type="string",description="Enabled ID from list. Omit for Test."),
        after=dict(type="array",items=dict(type="integer"),description="Earlier step numbers, starting at 1."),
        instructions=dict(type="string")),required=["role"])
    params=dict(type="object",properties=dict(
        action=dict(type="string",enum=["list","inspect","recommend","run","save","status"]),
        name=dict(type="string",description="Team name"),goal=dict(type="string",description="Self-contained task"),
        model=dict(type="string",description="Enabled model ID for a built-in preset"),
        steps=dict(type="array",items=step),parallel=dict(type="integer")),
        required=["action"])
    return [dict(type="function",function=dict(name="workflow",description=description,parameters=params))]


def probe(catalog):
    # One model-list request per enabled connection, never an inference request.
    groups={}
    for key,m in catalog.items():
        ep=m["endpoint"]
        groups.setdefault((ep["url"],ep["key"]),[]).append((key,ep["model"]))
    def one(item):
        (url,key),choices=item
        errors={}
        try:
            entries=app.fetch_model_info(url,key,timeout=5,errors=errors)
        except Exception:
            entries=[]
            errors["failed"]=True
        byid={row.get("id"):row for row in entries if isinstance(row,dict)}
        loaded=[row for row in byid.values() if app._entry_is_loaded(row)]
        out={}
        for i,name in choices:
            row=byid.get(name)
            if errors:
                state="Check failed"
            elif row is None:
                state="Not listed" if entries else "No listing"
            elif app._entry_is_loaded(row):
                state="Loaded"
            elif any(row.get(k) is False for k in ("loaded","serving","is_loaded","currently_loaded")):
                state="Not loaded"
            elif loaded:
                state="Other model loaded"
            else:
                state="Listed"
            out[i]=dict(state=state,context=app._entry_context_length(row) if row else 0,ts=time.time())
        return out
    with ThreadPoolExecutor(max_workers=4) as pool:
        return {k:v for result in pool.map(one,groups.items()) for k,v in result.items()}


SHORT = "\n[Shortened for context. Full report in Workflows > History.]\n"


def fit(parts, window, task, *, budget=None):
    """Share remaining space fairly. Keep each step's heading and final decision."""
    if budget is None:
        budget = int(window or app.AGENT_CTX_UNKNOWN_DEFAULT)*2 - 3000 - len(task)
    if not parts:
        return ""
    if sum(map(len,parts)) <= budget:
        return "".join(parts)
    if budget < len(parts)*(len(SHORT)+80):
        return "\n[Insufficient context for the handoff. Read the full reports in Workflows > History before deciding.]"
    remaining=budget
    output=list(parts)
    for rank,i in enumerate(sorted(range(len(parts)),key=lambda k:len(parts[k]))):
        part=parts[i]
        share=remaining//(len(parts)-rank)
        if len(part)>share:
            keep=share-len(SHORT)
            head=max(40,keep//3)
            output[i]=part[:head]+SHORT+part[-(keep-head):]
        remaining-=len(output[i])
    return "".join(output)


def confirm(w,d,labels,*,saving=False,manual=False):
    """One app-owned approval, tied to the originating chat."""
    if not w._win or not w._dialogs:
        return None
    cid=d["cid"]
    rows=[]
    for n,step in enumerate(d["steps"],1):
        role=step["role"]
        access={"Developer":"Private edits","Test":"Project command"}.get(role,"Read only")
        rows.append(dict(number=n,role=role,access=access,model=labels[n-1],
                         instructions=step.get("instructions",""),after=step.get("after",[])))
    stop=w._stop_event                                          # asked from other threads too
    def cancelled():
        return w._closed or w.current_chat_id!=cid or (not manual and stop.is_set())
    if cancelled():
        return None
    if not manual:
        w._post(lambda: w._set_status("Waiting for workflow approval"))
        w._await_user_begin()
    try:
        answer=w._dialogs._ask("workflow","Save team?" if saving else "Run workflow?",
            d.get("goal",""),default=False,timeout=None,cancel=cancelled,
            extra=dict(project=d.get("project",""),folder=d.get("folder",""),team=d.get("name",""),
                       steps=rows,saving=saving))
        return None if cancelled() else answer is True
    finally:
        if not manual:
            w._await_user_end()


class Access:
    def __init__(self,manager):
        self.manager=manager
        self.path=manager.path.with_name("workflow_access.json")
        self.health={}
        self.inbox={}
        self.lock=threading.Lock()
        self.prefs=dict(mode="Ask first",enabled=None,projects={},continuation=True)
        if self.path.exists():
            try:
                cfg=json.loads(self.path.read_text("utf8"))
                if cfg["mode"] not in MODES or not isinstance(cfg["enabled"],list) or not isinstance(cfg["projects"],dict):
                    raise ValueError()
                self.prefs.update(cfg)
            except Exception:
                self.prefs.update(mode="Manual",enabled=[])
        manager.prefs=self.prefs

    def save(self,d,project,catalog):
        if d["mode"] not in MODES or not isinstance(d["enabled"],list):
            raise ValueError("Invalid workflow preferences.")
        if set(d["enabled"])-set(catalog):
            raise ValueError("Connections changed. Reopen Workflows.")
        projects=dict(self.prefs["projects"])
        if project:
            projects[project]=str(d.get("preferred",""))[:70]
        cfg=dict(mode=d["mode"],enabled=list(dict.fromkeys(d["enabled"])),
                 projects=projects,continuation=bool(d.get("continuation")))
        app._atomic_write(self.path,json.dumps(cfg,ensure_ascii=False))
        self.prefs=self.manager.prefs=cfg

    def recent(self,key):
        h=self.health.get(key,{})
        return h if time.time()-h.get("ts",0)<300 else {}

    def complete(self,run):
        if not run.get("from_ai"):
            return
        cid=run["cid"]
        pieces=[f"\n{s['number']} {s['role']} ({s['state']})\n"+str(s.get("report") or s.get("activity") or "")
                for s in run["steps"]]
        w=self.manager.w
        note="[Workflow update, reference material] "+run["name"]+" · "+run["state"]+"\n"+run.get("note","")
        window=turns.within(turns.Turn(cid,""),lambda: app._ctx_override(w.settings) or w._ctx_window()) or app.AGENT_CTX_UNKNOWN_DEFAULT
        used=w._ctx_used_last() if w.current_chat_id==cid else 0
        note+=fit(pieces,max(1,window-used),note)
        if any(s.get("changes") for s in run["steps"]):
            note+="\nEdits are proposals. Check Agents for applied changes."
        with self.lock:
            self.inbox[cid]=note
        if self.prefs["continuation"] and self.prefs["mode"]!="Manual":
            w._agent_autowake_request(cid)

    def take(self,cid):
        with self.lock:
            return self.inbox.pop(cid,"")

    def prepare(self,cid,args):
        from workflows import PRESETS,ROLES,clean,models,hub
        w=self.manager.w
        if not cid or w.current_chat_id!=cid or w._run_chat_id!=cid or w._stop_event.is_set() or w._closed:
            raise ValueError("Chat is no longer active.")
        if self.prefs["mode"]=="Manual" or w._tool_chip_state("delegate_task")=="off" or w._perm_get("delegate_task")=="off" or w._tools_off_snapshot() is not None:
            raise ValueError("Workflow delegation is disabled.")
        if app.chat_plan(w.current_chat()):
            raise ValueError("Leave Plan mode to use workflows.")
        info=self.manager.dispatch("get",dict(cid=cid))
        project=info["project"]
        preferred=self.prefs["projects"].get(project,"")
        catalog=models(w)
        ids={i:dict(label=m["label"],availability=self.recent(i).get("state","Availability unknown")) for i,m in catalog.items()}
        teams=info["teams"]
        name=str(args.get("name") or "").strip()
        action=args.get("action")
        if action=="list":
            return dict(reply=dict(models=ids,builtins=list(PRESETS),saved=list(teams),preferred=preferred,
                mode=self.prefs["mode"],linked=bool(info["folder"]),test_configured=bool(info["test"])))
        if action=="status":
            r=info["run"] or next(iter(info["history"]),None)
            if not r:
                return dict(reply="No workflow runs.")
            available=(app._ctx_override(w.settings) or w._ctx_window() or app.AGENT_CTX_UNKNOWN_DEFAULT)-w._ctx_used_last()
            share=max(0,available*2-3000)//max(1,len(r["steps"]))
            reports=[fit([s.get("report","")],None,"",budget=share) if s.get("report") else "" for s in r["steps"]]
            return dict(reply=dict(name=r["name"],state=r["state"],steps=[dict(role=s["role"],state=s["state"],
                report=report) for s,report in zip(r["steps"],reports)]))
        if action=="recommend":
            goal=str(args.get("goal","")).lower()
            guess=preferred or ("Fix and verify" if any(k in goal for k in ("fix","bug","crash")) else
                "Multi-model review" if "review" in goal else "Game prototype" if "game" in goal else "Feature development")
            return dict(reply=dict(suggestion=guess,preferred=preferred,alternatives=list(PRESETS)+list(teams)))
        if action=="inspect":
            if name in teams:
                return dict(reply=teams[name])
            if name not in PRESETS:
                raise ValueError("Unknown team. Use list.")
            return dict(reply=[dict(role=r,after=a,purpose=ROLES[r]) for r,a in PRESETS[name]])
        if action not in ("run","save"):
            raise ValueError("Unknown workflow action.")
        if action=="save" and (not name or len(name)>70 or name in teams or name in PRESETS):
            raise ValueError("Choose a unique name up to 70 characters.")
        if action=="run" and cid in self.manager.active:
            raise ValueError("A workflow is already queued or running.")
        if action=="run" and name in teams and not args.get("steps"):
            d=clean(teams[name])
        else:
            raw=args.get("steps")
            if not raw and name in PRESETS:
                raw=[dict(role=r,after=a) for r,a in PRESETS[name]]
            if not isinstance(raw,list) or not raw:
                raise ValueError("Provide steps or a valid team name.")
            steps=[]
            for n,s in enumerate(raw,1):
                if not isinstance(s,dict) or s.get("role") not in ROLES:
                    raise ValueError(f"Step {n} needs a valid workflow role.")
                role=s["role"]
                model=s.get("model") or args.get("model") or ""
                if isinstance(model,str):
                    model=model.strip()
                if role!="Test" and not model and len(ids)==1:
                    model=next(iter(ids))
                if role!="Test" and not isinstance(model,str):
                    raise ValueError(f"Step {n} ({role}) needs a model ID from workflow list.")
                steps.append(dict(role=role,model=model,after=s.get("after",[]),instructions=s.get("instructions","")))
            d=clean(dict(name=name or "Temporary team",parallel=args.get("parallel",2),limit=0,minutes=0,steps=steps))
        labels=[]
        for n,s in enumerate(d["steps"],1):
            if s["role"]=="Test":
                if action=="run" and not info["test"]:
                    raise ValueError("Set the project test command first.")
                labels.append(info["test"] or "No command configured")
            else:
                if not s["model"]:
                    raise ValueError(f"Step {n} ({s['role']}) is missing a model. Choose an enabled ID from workflow list. For a preset, set one top-level model for all AI steps.")
                if s["model"] not in ids:
                    raise ValueError(f"Step {n} ({s['role']}) has an invalid or disabled model ID. Choose an enabled ID from workflow list.")
                m=ids[s["model"]]
                labels.append(m["label"]+" · "+m["availability"])
        d.update(project=project,folder=info["folder"],test=info["test"],cid=cid,goal=str(args.get("goal","")))
        if action=="run":
            if any(s["role"]=="Developer" for s in d["steps"]) and not d["folder"]:
                raise ValueError("Link a project folder in Projects before running a Developer step.")
            if not d["goal"].strip() and any(s["role"]!="Test" for s in d["steps"]):
                raise ValueError("Describe the workflow task first.")
            if len(d["goal"].strip())>24000:
                raise ValueError("Keep the task under 24,000 characters.")
        ask=(self.prefs["mode"]!="Automatic" or w._perm_get("delegate_task")=="ask" or action=="save"
             or any(s["role"]=="Test" for s in d["steps"]))
        return dict(spec=d,labels=labels,ask=ask,mode=self.prefs["mode"])

    def invoke(self,args):
        w=self.manager.w
        cid=w._ctx_chat_id()
        if w._agent_ctx() is not None or not hasattr(self.manager,"call"):
            return "ERROR: Workflow tools are available to the main chat only."
        call=self.manager.call
        plan=call(self.prepare,cid,args)
        if "error" in plan:
            return "ERROR: Invalid workflow request. "+str(plan["error"])
        if "reply" in plan:
            return json.dumps(plan["reply"],ensure_ascii=False)
        d=plan["spec"]
        saving=args["action"]=="save"
        wait=""
        if plan["ask"]:
            started=time.monotonic()
            approved=confirm(w,d,plan["labels"],saving=saving)
            wait=f" Approval wait {time.monotonic()-started:.1f}s."
            if approved is None:
                return "ERROR: Workflow approval interrupted. Nothing was started."+wait
            if not approved:
                w._post(lambda: w._set_status("Workflow declined"))
                return "ERROR: Declined. User declined the workflow request. Nothing was started. Do not retry."+wait
        w._post(lambda: w._set_status("Checking workflow request"))
        def commit():
            if plan!=self.prepare(cid,args):
                raise ValueError("Workflow settings changed. Review and retry.")
            if saving:
                self.manager.dispatch("save",d)
                return "Team saved."
            self.manager.dispatch("start",d,from_ai=True)
            return "Workflow queued. End this turn so it can run. Results return to this chat."
        result=call(commit)
        if isinstance(result,dict):
            return "ERROR: Workflow request failed. "+str(result.get("error","Workflow unavailable."))+wait
        return result+wait
