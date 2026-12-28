"""Chat-owned workflow scheduler. Only the desktop pump mutates runs and presets."""
import copy
import workflow_ai
import json
import time
import uuid
from pathlib import Path

import deskpilot as app
import project_hub as hub

ROLES = {
    "Planner": "Break the request into concrete changes, affected files and acceptance checks.",
    "Developer": "Implement the requested change in your private workspace. Report the files changed and checks performed.",
    "Game designer": "Design the mechanics, controls and feedback. Cover frame timing, progression and playtesting.",
    "UI designer": "Review layout, interaction states, keyboard use, scaling and visual consistency.",
    "Debugger": "Trace the reported behavior to a cause. Separate observations from hypotheses and give a reproduction.",
    "Reviewer": "Review the supplied change or code independently. Prioritize correctness, regressions and missing tests. Cite files and lines.",
    "QA": "Design repeatable regression checks, expected results and edge cases. Distinguish proposed checks from tests actually run.",
    "Lead": "Compare the upstream reports. Identify disagreements, unresolved evidence and recommended next actions.",
    "Test": "Run the linked project's saved test command."
}
PRESETS = {
    "Feature development": [("Planner",[]),("Developer",[1]),("Reviewer",[2]),("QA",[2,3])],
    "Game prototype": [("Game designer",[]),("UI designer",[]),("Developer",[1,2]),("QA",[3])],
    "Multi-model review": [("Reviewer",[]),("Reviewer",[]),("Lead",[1,2])],
    "Fix and verify": [("Debugger",[]),("Developer",[1]),("Reviewer",[2]),("Test",[2,3])],
    "Regression test": [("Test",[])],
}
OPEN = {"Queued", "Running", "Paused"}


def clean(d):
    steps=[]
    for i,s in enumerate(d["steps"]):
        deps=sorted(set(map(int,s["after"])))
        if s["role"] not in ROLES or any(n<1 or n>i for n in deps):
            raise ValueError("Dependencies must refer to earlier steps.")
        steps.append(dict(role=s["role"],after=deps,model=str(s.get("model") or "").strip(),
                          instructions=str(s.get("instructions","")).strip()[:4000]))
    if not 1<=len(steps)<=12:
        raise ValueError("Use 1 to 12 steps.")
    limits={k:int(d[k]) for k in ("parallel","minutes","limit")}
    limits["tokens"]=int(d.get("tokens") or 0)
    if not 1<=limits["parallel"]<=app.AGENT_MAX_PARALLEL or min(limits.values())<0:
        raise ValueError("Check parallelism and use nonnegative limits.")
    return dict(name=str(d["name"]).strip()[:70] or "Custom team",steps=steps,**limits)


def models(w,all_configured=False):
    out={}
    for i,m in w._lab.catalog(configured_only=True).items():
        c=m["conn"]
        ep=dict(url=c["server_url"],key=c.get("api_key") or "sk-local",model=c["model_name"],
                name=m["label"],fallback="",ctx_override=app._ctx_override(c))
        out[i]=dict(label=m["label"],endpoint=ep,provider=app.provider_routing_body(c))
    names=app.endpoint_names(w.settings)
    for slot in ("consultant","consultant2"):
        if app.consultant_slot(w.settings,slot) and slot not in names:
            names.append(slot)
    for name in names:
        ep=app.resolve_agent_endpoint(w.settings,name)
        if ep["url"] and ep["model"] and not ep["fallback"]:
            from model_lab import identity
            key=identity(dict(server_url=ep["url"],model_name=ep["model"],context_window_override=ep.get("ctx_override")))
            out["agent:"+key+":"+name[:70]]=dict(label=name+" · "+ep["model"],endpoint=ep)
    if app.plan.is_plan(w.settings.get("server_url")):
        out={k:m for k,m in out.items() if app.plan.is_plan(m["endpoint"]["url"]) or (k.startswith("agent:") and app.helper_allowed(w.settings,m["endpoint"]["url"]))}
    enabled=w._flows.prefs["enabled"]
    if all_configured or enabled is None:
        return out
    return {k:m for k,m in out.items() if k in enabled}


def history(chat):
    rows=copy.deepcopy(chat.get("workflow_history",[]))
    for run in rows:
        if run["state"]=="Running":
            run["state"]="Interrupted"
            for s in run["steps"]:
                if s["state"] in OPEN:
                    s["state"]="Interrupted"
    return rows


class Manager:
    def __init__(self,w):
        self.w=w
        self.active={}
        self.next_tick=0
        self.path=Path(app.CHATS_FILE).parent/"workflow_teams.json"

        self.access=workflow_ai.Access(self)

    def dispatch(self,action,d,from_ai=False):
        w=self.w
        cid=w.current_chat_id
        if not cid or cid!=d.get("cid"):
            raise ValueError("Chat changed. Reopen Workflows.")
        chat=w.current_chat()
        project=app.chat_project(chat)
        current=self.active.get(cid)
        if action=="poll":
            return dict(run=copy.deepcopy(current.run) if current else None)
        if action=="log":
            result=w._panel_agent_transcript(cid,d["uid"],0)
            return dict(entries=[dict(kind=e.get("kind"),text=str(e.get("text",""))[:3000],
                       sender=e.get("sender","")) for e in result["entries"]
                       if e.get("kind") not in ("tool","result","spec","thinking","reasoning")][-60:])
        teams=json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}
        if action=="preferences":
            self.access.save(d,project,models(w,True))
        elif action=="recover":
            if current or w._busy:
                raise ValueError("Wait for this chat to be idle.")
            old=next((r for r in history(chat) if r["id"]==d["id"]),None)
            if not old or old.get("project")!=project:
                raise ValueError("Choose a run from this project.")
            prior=old["steps"]
            if prior[-1]["role"]!="Lead" or not all(s["role"]=="Reviewer" and not s["after"] for s in prior[:-1]):
                raise ValueError("Only independent reviews followed by a Lead can be recovered here.")
            partial=bool(d.get("partial"))
            keep=[s for s in prior[:-1] if s["state"]=="Done" or not partial]
            if not keep:
                raise ValueError("No completed reviews to hand off.")
            spec=dict(old,folder=hub.read(project).get("folder","") if project else "",
                      tokens=int(d.get("tokens") or 0),steps=copy.deepcopy(keep+[prior[-1]]))
            spec["steps"][-1]["after"]=list(range(1,len(keep)+1))
            if partial:
                spec["steps"][-1]["instructions"]=("Some reviewers failed. Synthesize only the completed reviews. "+
                    spec["steps"][-1].get("instructions",""))[:4000]
            reused={i for i,x in enumerate(keep,1) if x["state"]=="Done"}
            for i,x in enumerate(spec["steps"],1):
                override=d.get("assignments",{}).get(str(x.get("number")))
                if override and i not in reused:
                    x["model"]=override
            run=Run(w,cid,project,spec,reused)
            for i,prev in enumerate(keep,1):
                if i in reused:
                    run.steps[i-1].update(state="Done",report=prev["report"],label=prev["label"],activity="Reused completed report")
                else:
                    run.steps[i-1]["partial"]=prev.get("report","")
            run.run.update(recovered_from=old["id"],from_ai=old.get("from_ai",False),cid=cid)
            run.asked=time.time()
            self.active[cid]=run
            run.persist()
        elif action in ("save","delete"):
            if action=="save":
                team=clean(d)
                teams[team["name"]]=team
            else:
                teams.pop(d["name"],None)
            app._atomic_write(self.path,json.dumps(teams,ensure_ascii=False))
        elif action in ("stop","resume"):
            if not current or current.run["id"]!=d["id"]:
                raise ValueError("That run has ended.")
            if action=="stop":
                current.stop("Cancelled")
                self.active.pop(cid,None)
                w._chrome_dirty=True
            else:
                for s in current.steps:
                    if s["state"]=="Paused":
                        s.update(state="Queued",approved=True)
                current.asked=time.time()
        elif action=="start":
            if current or (w._busy and not from_ai):
                raise ValueError("Wait for the current turn or workflow to finish.")
            run=Run(w,cid,project,d)
            run.run.update(from_ai=from_ai,cid=cid)
            run.asked=0.0 if from_ai else time.time()
            self.active[cid]=run
            run.persist()
        elif action!="get":
            raise ValueError("Unknown workflow action.")
        p=hub.read(project) if project else {}
        catalog=models(w)
        rows=history(chat)
        active=self.active.get(cid)
        return dict(project=project,folder=p.get("folder",""),test=p.get("test",""),
                    roles=ROLES,templates=PRESETS,teams=teams,models={i:m["label"] for i,m in catalog.items()},
                    access=dict(mode=self.prefs["mode"],preferred=self.prefs["projects"].get(project,""),
                        continuation=self.prefs["continuation"],cap=0,
                        choices=[dict(id=i,label=m["label"],enabled=i in catalog,
                            status=self.access.recent(i).get("state","Availability unknown") if i in catalog else "Disabled") for i,m in models(w,True).items()]),
                    run=copy.deepcopy(active.run) if active else None,
                    history=[r for r in rows if not active or r["id"]!=active.run["id"]])

    def badge(self,cid):
        active=self.active.get(cid)
        if not active:
            return ""
        if any(s["state"]=="Paused" for s in active.steps):
            return "Review"
        return "%d/%d" % (sum(s["state"]=="Done" for s in active.steps),len(active.steps))

    def tick(self):
        if not self.active or time.monotonic()<self.next_tick:
            return
        self.next_tick=time.monotonic()+.4
        for cid,run in list(self.active.items()):
            try:
                run.advance()
            except Exception as exc:
                try:
                    run.stop("Failed",str(exc))
                except Exception:
                    run.run.update(state="Failed",note=str(exc))
            if run.run["state"]!="Running":
                self.active.pop(cid,None)
                self.w._chrome_dirty=True
                self.access.complete(run.run)


class Run:
    def __init__(self,w,cid,project,d,reused=()):
        self.w,self.cid,self.project=w,cid,project
        self.asked=0.0                                  # when the user started it by hand: a Stop before that does not hold it back
        self.run=clean(d)
        self.steps=self.run["steps"]
        goal=d.get("goal","").strip()
        if not goal and any(s["role"]!="Test" for s in self.steps):
            raise ValueError("Describe the task first.")
        if len(goal)>24000:
            raise ValueError("Keep the task under 24,000 characters.")
        self.run.update(goal=goal,project=project,state="Running",id=uuid.uuid4().hex,started=time.time())
        self.jobs={}
        self.patches={}
        self.selected={}
        self.profile=hub.read(project) if project else {}
        self.folder=self.profile.get("folder","")
        if project!=d.get("project") or self.folder!=d.get("folder",""):
            raise ValueError("The linked project changed. Reopen Workflows.")
        catalog=models(w)
        for n,s in enumerate(self.steps,1):
            s.update(number=n,state="Queued")
            if n in reused:
                continue
            if s["role"]=="Test":
                if any(x["role"]=="Developer" for x in self.steps[n:]):
                    raise ValueError("Place the project test after all development steps.")
                if not self.profile.get("test") or self.profile["test"]!=d.get("test"):
                    raise ValueError("Save a test command in Projects and reopen Workflows.")
                s["label"]=self.profile["test"]
            else:
                choice=catalog.get(s["model"])
                if not choice:
                    why="uses an invalid or disabled model ID" if s["model"] else "is missing a model"
                    raise ValueError(f"Step {n} ({s['role']}) {why}. Choose an enabled model in Workflows.")
                self.selected[n]=dict(choice,steps=self.run["limit"],tokens=self.run["tokens"])
                s["label"]=choice["label"]
                if s["role"]=="Developer":
                    if not self.folder:
                        raise ValueError("Link a project folder in Projects for development steps.")
                    hub.directory(self.profile)
                    error=w._agent_mode_folder("edit",self.folder)[2]
                    if error:
                        raise ValueError(error)
        self.check()

    def check(self):
        w=self.w
        if app.chat_project(w.current_chat())!=self.project:
            raise ValueError("Project changed during the workflow.")
        if self.profile:
            hub.required(self.profile)
        if any(s["role"]=="Developer" for s in self.steps) and w.current_chat().get("plan"):
            raise ValueError("Leave Plan mode before starting development.")
        if self.selected and (w._tools_off_snapshot() is not None or
                w._tool_chip_state("delegate_task")=="off" or w._perm_get("delegate_task")=="off"):
            raise ValueError("Delegation is disabled in this chat.")

    def persist(self):
        def update(chat):
            previous=[r for r in chat.get("workflow_history",[]) if r["id"]!=self.run["id"]]
            chat["workflow_history"]=[copy.deepcopy(self.run)]+previous[:11]
        self.w._chat_mutate(update,self.cid)
        self.w._chrome_dirty=True

    def stop(self,state,note=""):
        for s in self.steps:
            if s["state"] not in OPEN:
                continue
            job=self.jobs.get(s["number"])
            if job:
                if s["role"]=="Test":
                    self.w._bg_kill(job.id)
                elif job.task_no==1 and job.state not in app.AGENT_TERMINAL:
                    self.w._agent_stop(job,why="workflow stopped")
            s.update(state=state,ended=time.time())
        self.run.update(state=state,ended=time.time(),note=note)
        self.persist()

    def start(self,s):
        w=self.w
        self.check()
        n=s["number"]
        role=s["role"]
        if role=="Test":
            if any(x["state"] in OPEN and x["role"] in ("Developer","Test") for x in self.steps[:n-1]):
                s["activity"]="Waiting for project work"
                return
            if any(x["state"] in ("Failed","Blocked") and x["role"]=="Developer" for x in self.steps[:n-1]):
                s.update(state="Blocked",activity="Development failed")
                return
            if not s.get("approved") and any(x.get("changes") for x in self.steps[:n-1]):
                s.update(state="Paused",activity="Review and apply the desired changes in Agents, then run tests on the project folder.")
                return
            p=self.profile
            result=hub.approved_command(w,p,dict(kind="test",command=p["test"],folder=self.folder),self.cid,workflow=True)
            if not result.get("ok"):
                raise ValueError(result.get("error","Test command failed to launch."))
            job=w._bg_get(result["id"])
            s.update(commandId=result["id"],activity="Running project tests")
        else:
            if w._agent_make_room(self.cid,1)[0] or w._agent_names_room(1)[0]:
                s["activity"]="Waiting for an agent slot"
                return
            context="Project folder: "+(self.folder or "No linked folder")+"\n"
            choice=self.selected[n]
            if models(w).get(s["model"],{}).get("endpoint") != choice["endpoint"]:
                raise ValueError("Step "+str(n)+" model is no longer enabled. Select a model in Workflows.")
            parts=[]
            if s.get("partial"):
                parts.append("\nEarlier unfinished review, use as notes only:\n"+s["partial"])
            for dep in s["after"]:
                prev=self.steps[dep-1]
                parts.append(f"\nStep {dep} - {prev['role']} (reference material)\n"+prev["report"])
            window=choice["endpoint"].get("ctx_override") or w._flows.access.recent(s["model"]).get("context")
            if not window and choice["endpoint"]["url"]==w._conn_on_screen().get("server_url"):
                window=app._entry_context_length((getattr(w,"_lab_info",{}) or {}).get(choice["endpoint"]["model"],{}))
            patches=[f"\nStep {dep}"+self.patches[dep] for dep in s["after"] if dep in self.patches]
            # The worker knows its actual tools, team notes and model window.
            if parts:
                choice["handoff"]=(parts,patches,window)
            mode="edit" if role=="Developer" else "read"
            task=ROLES[role]+"\n"+s["instructions"]+"\n\nUser task\n"+self.run["goal"]
            job=w._agent_spawn_with(self.cid,self.project,None,task,context,s["label"],
                    mode=mode,folder=self.folder,title=f"{n} · {role}",role=role,workflow=self.selected[n],asked=self.asked)
            s.update(uid=job.uid,agent=job.name,activity=job.activity)
        self.jobs[n]=job
        s.update(state="Running",started=time.time())

    def collect(self,s):
        n=s["number"]
        j=self.jobs[n]
        if s["role"]=="Test":
            j.poll()
            if j.finished is None:
                return
            log=j.text("out")+"\n"+j.text("err")
            s.update(state="Done" if j.rc==0 and not j.killed else "Failed",
                     code=j.rc,report=("Exit code "+str(j.rc)+"\n"+log))
        else:
            if j.task_no!=1:
                s.update(state="Failed",report="Agent reassigned before handoff.")
            else:
                s["shortened"]=self.selected[n].get("shortened",False)
                s.update(activity=j.activity,steps=j.steps,calls=j.calls,tokens=j.tokens,
                         spend=app.agent_spend_text(j.tok_in,j.tok_out,j.cost,j.cost_n,j.cost_gap))
                if j.state not in app.AGENT_TERMINAL and j.state!="done":
                    return
                r=j.result or {}
                done=app.agent_result_state(r)=="done"
                s["outcome"]=app.agent_outcome(r.get("state"))
                report=str(r.get("report") or "")
                if not done:
                    report=str(r.get("note") or j.error or r.get("state") or j.state)+"\n"+report
                s.update(state="Done" if done else "Failed",report=report)
                diff=r.get("diff") or {}
                edits=[f"\n{rel}\n{body}" for key in ("changed","added") for rel,_,body in diff.get(key,[])]
                edits.extend("\nDeleted "+rel for rel in diff.get("deleted",[]))
                if s["role"]=="Developer" and (not r.get("workspace") or diff.get("error")):
                    s.update(state="Failed",report=(str(diff.get("error") or "No editing workspace available.")+"\n"+s["report"]))
                if edits:
                    s["changes"]=len(edits)
                    patch="".join(edits)
                    self.patches[n]="\nProposed changes\n"+patch
        s.update(ended=time.time(),activity="")

    def advance(self):
        w=self.w
        if w._closed or self.cid not in w.chats["chats"]:
            self.stop("Interrupted")
            return
        if self.run["minutes"] and time.time()-self.run["started"]>=60*self.run["minutes"]:
            self.stop("Timed out")
            return
        before=[s["state"] for s in self.steps]
        for s in self.steps:
            if s["state"]=="Running":
                self.collect(s)
        count=sum(s["state"]=="Running" for s in self.steps)
        for s in self.steps:
            if s["state"]!="Queued":
                continue
            parents=[self.steps[i-1]["state"] for i in s["after"]]
            if any(p in ("Failed","Blocked") for p in parents):
                failed=[str(i) for i in s["after"] if self.steps[i-1]["state"] in ("Failed","Blocked")]
                s.update(state="Blocked",activity="Waiting stopped because prerequisite step(s) "+", ".join(failed)+" failed or were blocked.")
            elif all(p=="Done" for p in parents) and count<self.run["parallel"]:
                if w.current_chat_id!=self.cid or w._busy:
                    s["activity"]="Waiting for this chat to be active and idle"
                    continue
                self.start(s)
                count+=int(s["state"]=="Running")
        if not any(s["state"] in OPEN for s in self.steps):
            self.run.update(state="Done" if all(s["state"]=="Done" for s in self.steps) else "Failed",ended=time.time())
        if before!=[s["state"] for s in self.steps]:
            self.persist()
