"""Local usage accounting. One row per observed response. No prompts, URLs or keys."""
import datetime as dt
import math
from pathlib import Path
import sqlite3
from contextlib import closing

_EVENTS = "CREATE TABLE IF NOT EXISTS turn_events(call_id INTEGER PRIMARY KEY, wake_start INTEGER, team_received INTEGER)"
_PREFIX = """CREATE TABLE IF NOT EXISTS prefix_events(
 call_id INTEGER PRIMARY KEY, prefix_kind TEXT, prefix_count INTEGER, prefix_total INTEGER)"""
# Older builds insert into calls positionally. Keep that table intact and leave
# no side row when a provider omits writes (a reported zero is meaningful).
_WRITES = """CREATE TABLE IF NOT EXISTS cache_writes(
 call_id INTEGER PRIMARY KEY, cache_write INTEGER NOT NULL)"""
_CALLS_WITH_WRITES = " FROM calls LEFT JOIN cache_writes w ON calls.id=w.call_id"
_PREFIX_KINDS = {"baseline", "options", "tools", "instructions", "user", "assistant",
                 "tool_call", "tool_result", "other", "shorter", "appended", "unchanged"}
_SCHEMA = """CREATE TABLE IF NOT EXISTS calls(
 id INTEGER PRIMARY KEY, stamp TEXT, cid TEXT, project TEXT, source TEXT,
 model TEXT, role TEXT, actor TEXT, inp INTEGER, output INTEGER, cached INTEGER,
 reasoning INTEGER, usd REAL, estimated INTEGER, history INTEGER, tools INTEGER,
 instructions INTEGER, current INTEGER, memory INTEGER, tool_results INTEGER,
 retry INTEGER, auto INTEGER)"""
_last_error = ""
INCLUDED = ("ChatGPT plan", "Claude plan", "Local")     # sources without a price for each request

def _db(root):
    return sqlite3.connect(str(Path(root)/"deskpilot_usage.sqlite3"), timeout=2)

def _number(value):
    # Some providers send decimal strings. Never turn False or 0.5 into a
    # reported zero, which would count as a cache miss.
    if isinstance(value,str) and len(value)<=15 and value.isascii() and value.isdecimal():
        value=int(value)
    return value if type(value) is int and 0<=value<10**15 else None

def _detail(u,key,field):
    d=u.get(key)
    return _number(d.get(field) if isinstance(d,dict) else getattr(d,field,None))

def record(root,cid,project,source,model,role,actor,u,rate=None,parts=None,retry=False,auto=False):
    global _last_error
    if not root:
        return
    u=u or {}
    parts=parts or {}
    i,o=_number(u.get("prompt_tokens")),_number(u.get("completion_tokens"))
    cache=_detail(u,"prompt_tokens_details","cached_tokens")
    written=_detail(u,"prompt_tokens_details","cache_write_tokens")
    reasoning=_detail(u,"completion_tokens_details","reasoning_tokens")
    if i is not None and cache is not None and cache>i: cache=None
    # Reads and writes are separate subsets of the input, never extra tokens.
    if i is not None and written is not None and written+(cache or 0)>i: written=None
    if o is not None and reasoning is not None and reasoning>o: reasoning=None
    cost=None
    estimated=0
    if source not in INCLUDED:
        try:
            cost=float(u["cost"])
            if not math.isfinite(cost) or cost<0: cost=None
        except (KeyError,TypeError,ValueError,OverflowError):
            pass
        if cost is None and rate and i is not None and o is not None:
            price=i*float(rate[0])+o*float(rate[1])
            if math.isfinite(price) and price>=0: cost,estimated=price,1
    def size(*keys):
        return sum(_number(parts.get(k)) or 0 for k in keys)
    fields=(dt.datetime.now().isoformat(timespec="seconds"),str(cid or "")[:128],
            str(project or "")[:240],source,str(model or "Unknown")[:200],role,str(actor or "")[:128],
            i,o,cache,reasoning,cost,estimated,size("messages"),size("tools","mcp"),
            size("system"),size("current_input"),size("recall","workspace_index","project_index"),
            size("tool_results"),int(bool(retry)),int(bool(auto)))
    try:
        with closing(_db(root)) as db, db:
            db.execute(_SCHEMA)
            db.execute(_EVENTS)
            db.execute(_PREFIX)
            db.execute(_WRITES)
            cur=db.execute("INSERT INTO calls VALUES(NULL,"+",".join("?" for _ in fields)+")",fields)
            if written is not None:
                db.execute("INSERT INTO cache_writes VALUES(?,?)",(cur.lastrowid,written))
            if (source == "ChatGPT plan"
                    and parts.get("prefix_kind") in _PREFIX_KINDS):
                db.execute("INSERT OR REPLACE INTO prefix_events VALUES(?,?,?,?)",
                           (cur.lastrowid,parts["prefix_kind"],size("prefix_count"),size("prefix_total")))
            if "wake_start" in parts or "team_received" in parts:
                db.execute("INSERT OR REPLACE INTO turn_events VALUES(?,?,?)",
                           (cur.lastrowid,int(bool(auto and parts.get("wake_start"))),int(bool(parts.get("team_received")))))
    except (sqlite3.Error,OSError) as exc:
        _last_error=type(exc).__name__+" while recording usage. Totals may be incomplete."

def snapshot(chat):
    # Independent lifetime view. Never add these overlapping counters to the ledger.
    rows={}
    for msg in chat.get("messages",[]):
        if msg.get("role")!="assistant" or not msg.get("toks"): continue
        name=msg.get("dp_model") or "Unknown"
        r=rows.setdefault(name,dict(model=name,role="Main chat",output=0))
        r["output"]+=_number(msg.get("toks")) or 0
    # Durable agent rows can include cumulative totals on successive tasks.
    agents={}
    for a in chat.get("agents",[]):
        if not isinstance(a,dict):continue
        key=a.get("transcript") or a.get("job") or a.get("id")
        if not key:continue
        row=dict(role=a.get("name") or "Agent",model=a.get("model") or "Unknown",
                 inp=_number(a.get("tok_in")),output=_number(a.get("tok_out")),
                 usd=a.get("cost") if a.get("cost_n") else None)
        agents[str(key)]=row
    return list(rows.values())+list(agents.values())

# Preserve every reported read in cached. Only responses reporting both
# counts contribute to the numerator and denominator of the read percentage.
_TOTALS="""count(*) n, sum(inp) inp, sum(output) output, sum(cached) cached,
 sum(w.cache_write) cache_write, count(w.cache_write) cache_write_reports,
 sum(CASE WHEN inp IS NOT NULL THEN cached END) cache_read_paired,
 count(CASE WHEN inp IS NOT NULL THEN cached END) cache_paired_n,
 sum(CASE WHEN cached IS NOT NULL THEN inp END) cache_input,
 sum(reasoning) reasoning, sum(usd) usd,sum(estimated) estimated,
 sum(usd IS NULL AND source NOT IN """+str(INCLUDED)+""") unpriced,
 sum(inp IS NULL OR output IS NULL) missing, count(cached) cache_n, count(reasoning) reason_n,
 sum(history) history,sum(tools) tools,sum(instructions) instructions,sum(current) current,
 sum(memory) memory,sum(tool_results) tool_results,sum(retry) retry,sum(auto) auto,
 sum(CASE WHEN auto THEN coalesce(inp,0)+coalesce(output,0) ELSE 0 END) auto_tokens"""
def report(root, opts, titles, active, saved):
    today=dt.date.today()
    start={"today":today,"week":today-dt.timedelta(days=today.weekday()),
           "month":today.replace(day=1),"all":dt.date.min}.get(opts.get("period"),today)
    scope=str(opts.get("scope","all"))
    args=[start.isoformat()]
    where=" WHERE stamp>=?"
    if scope=="current" or scope.startswith("chat:"):
        where+=" AND cid=?"
        args.append((active or "__no_chat__") if scope=="current" else scope[5:])
    elif scope.startswith("project:"):
        where+=" AND project=?"
        args.append(scope[8:])
    if opts.get("source"):
        where+=" AND source=?"
        args.append(str(opts["source"]))
    with closing(_db(root)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute(_SCHEMA)
        db.execute(_EVENTS)
        db.execute(_PREFIX)
        db.execute(_WRITES)
        db.execute("BEGIN")
        def query(sql,params=()):
            return [dict(r) for r in db.execute(sql,params)]
        def summary(group=""):
            sql="SELECT "+(group+", " if group else "")+_TOTALS+_CALLS_WITH_WRITES+where
            if group:sql+=" GROUP BY "+group+" ORDER BY coalesce(sum(inp),0)+coalesce(sum(output),0) DESC"
            return query(sql,args)
        byChat=summary("cid")
        def title(cid):
            return titles.get(cid) or ("Unavailable chat" if cid else "Background")
        for r in byChat:r["title"]=title(r["cid"])
        turn_join=" LEFT JOIN turn_events e ON calls.id=e.call_id"
        total=summary()[0]
        total.update(query("SELECT coalesce(sum(e.wake_start),0) wakes, coalesce(sum(e.team_received),0) mid_updates, "
                           "count(CASE WHEN auto AND e.call_id IS NULL THEN 1 END) legacy_auto FROM calls"+turn_join+where,args)[0])
        # All comparisons in the selection, including those beyond the latest
        # 60 rows. A first request has no predecessor. Missing reads stay unknown.
        continuity=query("""
            SELECT count(*) compared,
                   count(CASE WHEN intact THEN 1 END) preserved,
                   count(CASE WHEN intact THEN cached END) reported,
                   count(CASE WHEN intact AND cached=0 THEN 1 END) zero_reads
            FROM (
                SELECT cached, p.prefix_kind IN ('appended','unchanged') AS intact
                FROM calls JOIN prefix_events p ON calls.id=p.call_id
            """+where+" AND source='ChatGPT plan' AND p.prefix_kind!='baseline')",args)[0]
        return dict(total=total,models=summary("source,model"),roles=summary("source,role,actor,model"),
                    continuity=continuity,by_chat=byChat,projects=summary("project"),daily=query(
                    "SELECT substr(stamp,1,10) day,"+_TOTALS+_CALLS_WITH_WRITES+where+" GROUP BY day ORDER BY day DESC",args),
                    recent=query("SELECT stamp,source,role,actor,model,inp,output,cached,reasoning,usd,estimated,retry,auto,"
                                 "w.cache_write,w.cache_write IS NOT NULL AS cache_write_reports,"
                                 "e.wake_start,e.team_received,p.prefix_kind,p.prefix_count,p.prefix_total"+_CALLS_WITH_WRITES+turn_join+
                                 " LEFT JOIN prefix_events p ON calls.id=p.call_id"+where+" ORDER BY id DESC LIMIT 60",args),
                    sources=[r[0] for r in db.execute("SELECT DISTINCT source FROM calls ORDER BY source")],
                    projectList=[r[0] for r in db.execute("SELECT DISTINCT project FROM calls ORDER BY project")],
                    chatList=[(r[0],title(r[0])) for r in db.execute("SELECT cid FROM calls WHERE cid<>'' GROUP BY cid ORDER BY max(id) DESC")],
                    first=db.execute("SELECT min(stamp) FROM calls").fetchone()[0],warning=_last_error,
                    active=title(active),saved=snapshot(saved))
