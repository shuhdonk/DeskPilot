"""Local, opt-in model selection and measurements for the web client."""
import hashlib
import json
import math
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import deskpilot as app

MODES = ['Manual', 'Suggest', 'Rules', 'Automatic']
WEIGHTS = dict(benchmarks=45, history=25, tools=15, speed=10, context=5, cost=0)
RATINGS = {'Excellent':100, 'Worked perfectly':100, 'Minor issues':75, 'Major issues':30, 'Failed':0}
CATEGORIES = {
    'Vision':r'image|photo|screenshot',
    'Review':r'review|audit',
    'Debugging':r'fix|bug[s]?|debug\w*|traceback|crash\w*|exception',
    'Planning':r'plan\w*|roadmap|architecture',
    'Documentation':r'docs?|document\w*|readme',
    'Summary':r'summar\w*|recap',
    'Games':r'games?|pygame|godot|unity|sprite\w*',
    'Creative':r'poem|story|creative|lyrics',
    'Tools':r'tools?|function call\w*',
    'Long context':r'long context',
    'Multi-file':r'multi.file|multiple files',
    'Editing':r'edit|refactor|rename',
    'Web':r'html|css|javascript|website|react|web',
    'Python':r'python|django|flask',
    'Coding':r'code|coding|implement|develop|apps?|program\w*|script|build',
    'Instructions':r'instructions?',
    'Chat':r'(?!)'}
CAPS = ['Context','Vision','Tools','Parallel tools','Structured output','Reasoning','Coding','Multimodal']
TESTS = {
    'Python':('Give only the printed Python list. x=[1,2,3,4]; x[1:3]=x[::2]; print(x)', '[1, 1, 3, 4]'),
    'Web':('A CSS content-box has width 90px, padding 5px and border 2px solid on all sides. Return only the border box width in pixels as an integer.', '104'),
    'Games':('A sprite starts at x=3 with vx=4. Each tick update vx+=2 then x+=vx. After 3 ticks return only x as an integer.', '27'),
    'Debugging':('Python: def add(v, xs=[]): xs.append(v); return len(xs)\nCalling add twice with only v returns 1 then 2. Reply only with the replacement default literal to allow initializing a fresh list in the function.', 'None'),
    'Multi-file':('a.py: N=4\nb.py: from a import N; M=N+3\nmain.py: import a,b; a.N=9; print(b.M*a.N)\nReturn only the printed number.', '63'),
    'Editing':('In "return user.id + user_id" rename only the variable user to account. Return only the modified line without quotes.', 'return account.id + user_id'),
    'Planning':('Build B needs D and A, D needs C, C needs A. Give only the four letters in a valid execution order with no spaces.', 'ACDB'),
    'Tools':('Call record with value 17 once.', ''),
    'Instructions':('Return just the second and fourth letters of abcdef in uppercase separated by /.', 'B/D'),
    'Long context':('Remember marker 71204.\n' + 'Filler item. '*2000 + '\nReturn only the marker number at the beginning.', '71204'),
    'Review':('Which line raises an exception in Python? Return only its number.\n1: x = [5]\n2: y = len(x)\n3: print(x[y])','3'),
    'Creative':('Write a three sentence game opening about a clockmaker on a moon. End on a choice.', ''),
    'Parallel tools':('Call record twice in one response with values 17 and 19.', ''),
    'Structured output':('Return a JSON object containing only the key n with integer value 17.', '{"n":17}'),
    'Vision':('Name the solid color in the image in one lowercase English word.', 'red')}
TASKS = {'Parallel tools':'Tools','Structured output':'Instructions'}
DEFAULT = dict(mode='Manual', weights=WEIGHTS, rules={}, configs={}, fallback=False, custom=[], stats={}, verified={})


def task(text):
    for key,pattern in CATEGORIES.items():
        if re.search(r'\b(?:'+pattern+r')\b',text,re.I):
            return key
    return 'Long context' if len(text)>16000 else 'Chat'


def identity(c):
    data=[str(c.get('server_url') or '').strip().rstrip('/'),c.get('model_name'),
          c.get('provider_routing') or '',str(c.get('context_window_override') or 0),str(c.get('max_tokens') or 0)]
    return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()[:24]


def number(v):
    try:
        n=float(v)
        if math.isfinite(n) and n>=0:
            return n
    except (ValueError,TypeError):
        pass


def measure(row,key,value):
    if number(value) is not None:
        row[key]=row.get(key,0)+float(value)
        row[key+'N']=row.get(key+'N',0)+1


def client(w,c):
    return w._client_for((c['server_url'] or '').strip(), (c.get('api_key') or '').strip() or 'sk-local')


def shorten(messages,budget):
    # Drop whole previous turns. Never orphan a tool response.
    users=[i for i,m in enumerate(messages) if m.get('role')=='user']
    if len(users)<2 or app.estimate_prompt_tokens(messages)<=budget:
        return messages,0
    def tail(i):
        return [m for m in messages[:users[i]] if m.get('role') in ('system','developer')]+messages[users[i]:]
    lo,hi=1,len(users)-1
    while lo<hi:
        mid=(lo+hi)//2
        if app.estimate_prompt_tokens(tail(mid))<=budget:
            hi=mid
        else:
            lo=mid+1
    return tail(lo),lo


class Lab:
    def __init__(self,w):
        self.w=w
        self.lock=threading.RLock()
        self.local=threading.local()
        self.last={}
        self.once={}
        self.jobs={}
        self.path=Path(app.CHATS_FILE).parent/'model_lab.json'
        self.data=dict(DEFAULT,configs={},stats={},verified={},custom=[],rules={})
        self.warning=''
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text(encoding='utf-8')))
            except Exception:
                self.warning='Could not load model_lab.json. Settings are in memory only.'

    def save(self):
        if self.warning:
            return
        try:
            app._atomic_write(self.path,json.dumps(self.data,ensure_ascii=False))
        except Exception:
            self.warning='Could not save Model Lab data. Changes are in memory only.'

    def catalog(self,configured_only=False):
        own=self.w.settings                         # with the connection of the chat it is asked for
        s=dict(own,**{k:own.get(k) for k in app.PROFILE_KEYS})
        models={}
        def add(c,name=''):
            c={k:c.get(k) for k in app.PROFILE_KEYS}
            if not c['model_name'] or not c['server_url']:
                return
            i=identity(c)
            if i in models:
                if name:
                    models[i]['label']=name+' · '+c['model_name']
                return
            host=urlsplit(c['server_url']).hostname or 'server'
            models[i]=dict(id=i,label=(name or host)+' · '+c['model_name'],conn=c)
        add(s)
        add(dict(own))
        for p in app._profiles(s):
            add(app.profile_apply(s,p['name']),p['name'])
        if configured_only:
            return models
        shown=self.w._conn_on_screen().get('server_url') if hasattr(self.w,'_conn_on_screen') else s.get('server_url')
        for name in (getattr(self.w,'_listed_models',[]) or []) if shown==s.get('server_url') else []:
            add(dict(s,model_name=name))
        return models

    def caps(self,m):
        i=m['id']
        c=m['conn']
        result={k:['Unknown',''] for k in CAPS}
        if c['server_url']==(self.w._conn_on_screen() if hasattr(self.w,'_conn_on_screen') else self.w.settings).get('server_url'):
            entry=getattr(self.w,'_lab_info',{}).get(c['model_name'],{})
            n=app._entry_context_length(entry)
            if n:
                result['Context']=['Reported',n]
            params=entry.get('supported_parameters') or []
            for k,p in [('Tools','tools'),('Parallel tools','parallel_tool_calls'),('Structured output','response_format'),('Reasoning','reasoning')]:
                if p in params:
                    result[k]=['Reported','Yes']
            arch=entry.get('architecture')
            if isinstance(arch,dict) and 'image' in (arch.get('input_modalities') or []):
                result['Vision']=result['Multimodal']=['Reported','Yes']
        if re.search('coder|codegemma|codestral',c['model_name'],re.I):
            result['Coding']=['Inferred','Yes']
        if re.search('vision|[-_]vl',c['model_name'],re.I) and result['Vision'][0]=='Unknown':
            result['Vision']=['Inferred','Yes']
        for k in self.data['verified'].get(i,[]):
            result[k]=['Verified','Yes']
        if int(c.get('context_window_override') or 0)>0:
            result['Context']=['Manual',int(c['context_window_override'])]
        for k,v in self.data['configs'].get(i,{}).get('caps',{}).items():
            if v:
                result[k]=['Manual',v]
        return result

    def status(self,cid):
        return dict(mode=self.data['mode'],once=self.once.get(cid,{}),last=self.last.get(cid,{}),warning=self.warning)

    def rank(self,models,key,size):
        rows=[]
        for i,m in models.items():
            r=self.data['stats'].get(i,{}).get(key,{})
            values={}
            why=[]
            for k in ('benchmarks','history','tools','speed','cost'):
                n=r.get(k+'N',0)
                if n:
                    avg=r[k]/n
                    values[k]=min(100,avg*2) if k=='speed' else 100/(1+avg) if k=='cost' else avg
                    why.append(f'{k} {avg:.3g} (n={n})')
            w=self.data['weights']
            samples=sum(r.get(k+'N',0) for k in ('benchmarks','history') if w[k])
            if not samples:
                continue
            window=self.caps(m)['Context'][1]
            if window and size:
                values['context']=min(100,int(window)*100/size)
                why.append('context '+str(window))
            total=sum(w[k] for k in values)
            score=round(sum(w[k]*v for k,v in values.items())/total,1)
            evidence=(len(r.get('cases',[])) if w['benchmarks'] else 0)+(r.get('historyN',0) if w['history'] else 0)
            rows.append(dict(id=i,label=m['label'],score=score,samples=samples,evidence=evidence,why=', '.join(why)))
        rows.sort(key=lambda x:-x['score'])
        best=rows[0] if rows else {}
        gap=best.get('score',0)-(rows[1]['score'] if len(rows)>1 else 0)
        confident=len(rows)>1 and gap>=5 and best['score']>=60 and min(x['evidence'] for x in rows[:2])>=3
        pick=best.get('id','') if len(rows)>1 and gap>0 and best['score']>=50 else ''
        return dict(task=key,ranking=rows,pick=pick,confidence='Moderate' if confident else 'Low' if pick else 'Insufficient',
                    automatic=pick if confident else '')

    def begin(self,cid,messages):
        with self.lock:
            models=self.catalog()
            active=identity(self.w.settings)
            once=self.once.pop(cid,{})
            content=next((m.get('content') for m in reversed(messages) if m.get('role')=='user'),'')
            parts=content if isinstance(content,list) else []
            text=' '.join(str(x.get('text','')) for x in parts if isinstance(x,dict)) if parts else str(content)
            key=once.get('task') or ('Vision' if any(isinstance(x,dict) and x.get('type')=='image_url' for x in parts) else task(text))
            mode=self.data['mode']
            if app.plan.is_plan(self.w.settings.get('server_url')):
                mode='Manual'
                once={}
            i=once.get('id')
            why='One turn' if i else mode
            if not i and mode=='Rules':
                i=self.data['rules'].get(key)
            elif not i and mode=='Automatic':
                rank=self.rank(models,key,app.estimate_prompt_tokens(messages))
                i=rank['automatic']
                why='Automatic · '+rank['ranking'][0]['why'] if i else 'Insufficient evidence · kept selection'
            if i and i not in models:
                raise ValueError('The assigned model is unavailable. Review Model Lab or choose a model for this turn.')
            if (i or active) not in models:
                return
            self.local.route=Route(self,cid,models,i or active,active,key,why)

    def end(self):
        route=getattr(self.local,'route',None)
        if route:
            with self.lock:
                self.local.route=None
                route.note('duration',time.monotonic()-route.started)
                route.display['ready']=route.success and not self.w._stop_event.is_set()
                self.save()
                self.w._chrome_dirty=True

    def checked(self,jid,rc):
        with self.lock:
            if jid in self.jobs:
                i,key,kind=self.jobs.pop(jid)
                measure(self.row(i,key),kind,int(rc==0))
                self.save()

    def row(self,i,key):
        return self.data['stats'].setdefault(i,{}).setdefault(key,{})

    def dispatch(self,action,d,cid):
        with self.lock:
            models=self.catalog()
            data=self.data
            i=d.get('id','')
            key=d.get('task','')
            if key and key not in CATEGORIES:
                raise ValueError('Unknown category')
            if i and i not in models:
                raise ValueError('Model unavailable. Reopen Model Lab.')
            if action=='preview':
                text=d.get('text','')
                history=(self.w.chats['chats'].get(cid) or {}).get('messages') or []
                return self.rank(models,key or task(text),app.estimate_prompt_tokens(history+[dict(role='user',content=text)]))
            if action=='settings':
                w={k:int(d['weights'][k]) for k in WEIGHTS}
                if d['mode'] not in MODES or any(v<0 or v>100 for v in w.values()):
                    raise ValueError('Check mode and weights (0–100).')
                rules={k:v for k,v in d['rules'].items() if k in CATEGORIES and v}
                for k,v in rules.items():
                    if v not in models and data['rules'].get(k)!=v:
                        raise ValueError('Model unavailable')
                data.update(mode=d['mode'],weights=w,rules=rules,fallback=bool(d['fallback']))
            elif action=='once':
                if i or key:
                    self.once[cid]=dict(id=i,task=key,label=models[i]['label'] if i else key)
                else:
                    self.once.pop(cid,None)
            elif action=='config':
                cfg=d['config']
                chain=cfg['chain']
                if i in chain or len(set(chain))!=len(chain) or any(v not in models for v in chain):
                    raise ValueError('Choose distinct available backups.')
                for k,hi in dict(temperature=2,top_p=1,max_tokens=100000000,trim=100,input=1e9,output=1e9).items():
                    v=cfg.get(k,'')
                    if v!='' and (number(v) is None or float(v)>hi or (k in ('trim','max_tokens') and float(v)<1)):
                        raise ValueError('Check '+k+' (maximum '+str(hi)+')')
                val=cfg['caps'].get('Context')
                if val and int(val)<1:
                    raise ValueError('Enter a positive context length')
                if cfg.get('max_tokens') and not str(cfg['max_tokens']).isdigit():
                    raise ValueError('Enter a whole token count.')
                data['configs'][i]=cfg
            elif action=='star':
                cfg=data['configs'].setdefault(i,{})
                cfg['favorite']=not cfg.get('favorite')
            elif action=='rate':
                turn=self.last.get(cid,{})
                if not turn.get('ready') or turn['token']!=d['token']:
                    raise ValueError('This reply has changed.')
                measure(self.row(turn['id'],turn['task']),'history',RATINGS[d['rating']])
                turn.update(ready=False,rating=d['rating'])
            elif action=='custom':
                if not d['prompt'].strip() or not key or not d['name'].strip():
                    raise ValueError('Enter a name, category and prompt.')
                data['custom'].append({k:d[k] for k in ('name','task','prompt','expected')})
            elif action=='remove':
                data['custom'].pop(int(d['index']))
            elif action=='reset':
                data['stats'].pop(i,None)
                data['verified'].pop(i,None)
            elif action=='run':
                selected=[models[x] for x in dict.fromkeys(d['ids'])]
                if not selected or len(selected)>2:
                    raise ValueError('Choose one or two models.')
                name=d.get('test','')
                if name.startswith('#'):
                    t=data['custom'][int(name[1:])]
                    prompt,expected,key=t['prompt'],t['expected'],t['task']
                elif name:
                    prompt,expected=TESTS[name]
                    key=TASKS.get(name,name)
                else:
                    prompt,expected=d['prompt'],''
                    key=key or task(prompt)
                if not prompt.strip():
                    raise ValueError('Enter a prompt.')
            elif action!='get':
                raise ValueError('Unknown action')
            if action!='run':
                if action not in ('get','once'):
                    self.save()
                self.w._chrome_dirty=True
                return dict(status=self.status(cid),active=identity(self.w.settings),models=[
                    dict(id=j,label=m['label'],caps=self.caps(m)) for j,m in models.items()],
                    tasks=list(CATEGORIES),tests=list(TESTS),ratings=list(RATINGS),modes=MODES,
                    **{k:data[k] for k in ('weights','configs','rules','fallback','custom','stats')})
        with ThreadPoolExecutor(max_workers=2) as pool:
            return dict(results=list(pool.map(lambda m:self.probe(m,name,key,prompt,expected),selected)))

    def probe(self,m,name,key,prompt,expected):
        i,c=m['id'],m['conn']
        cfg=self.data['configs'].get(i,{})
        request=dict(model=c['model_name'],messages=[dict(role='user',content=prompt)])
        preset(request,cfg)
        if c.get('max_tokens') and int(c['max_tokens'])>0:
            request.setdefault('max_tokens',int(c['max_tokens']))
        provider=app.provider_routing_body(c)
        if provider:
            request['extra_body']=dict(provider=provider)
        calls=name in ('Tools','Parallel tools')
        if calls:
            request['tools']=[dict(type='function',function=dict(name='record',parameters=dict(
                type='object',properties=dict(value=dict(type='integer')),required=['value'])))]
            if name=='Parallel tools':
                request['parallel_tool_calls']=True
        if name=='Structured output':
            request['response_format']=dict(type='json_object')
        if name=='Vision':
            import io,base64
            from PIL import Image
            img=io.BytesIO()
            Image.new('RGB',(128,128),'red').save(img,'PNG')
            request['messages'][0]['content']=[dict(type='text',text=prompt),dict(type='image_url',
                image_url=dict(url='data:image/png;base64,'+base64.b64encode(img.getvalue()).decode()))]
        start=time.monotonic()
        try:
            reply=client(self.w,c).with_options(timeout=180,max_retries=0).chat.completions.create(**request)
            msg=reply.choices[0].message
            answer=msg.content or ''
            passed=answer.strip()==expected.strip() if expected.strip() else None
            if calls:
                args=[(t.function.name,t.function.arguments) for t in msg.tool_calls or []]
                answer=json.dumps(args)
                expected='record(17)' if name=='Tools' else 'record(17) + record(19)'
                try:
                    passed=sorted((f,json.dumps(json.loads(a),sort_keys=True)) for f,a in args)==[
                        ('record',json.dumps(dict(value=n))) for n in ([17] if name=='Tools' else [17,19])]
                except Exception:
                    passed=False
            if name=='Structured output':
                try:
                    passed=json.dumps(json.loads(answer))=='{"n": 17}'
                except Exception:
                    passed=False
            elapsed=time.monotonic()-start
            with self.lock:
                row=self.row(i,key)
                measure(row,'probes',elapsed)
                if passed is not None:
                    measure(row,'benchmarks',100*passed)
                    fingerprint=hashlib.sha256(prompt.encode()).hexdigest()[:20]
                    cases=row.setdefault('cases',[])
                    if fingerprint not in cases and len(cases)<500:
                        cases.append(fingerprint)
                    if passed and name in CAPS:
                        caps=set(self.data['verified'].get(i,[]))
                        caps.add(name)
                        if name=='Vision':
                            caps.add('Multimodal')
                        if name=='Parallel tools':
                            caps.add('Tools')
                        self.data['verified'][i]=sorted(caps)
                self.save()
            return dict(label=m['label'],answer=answer,expected=expected,passed=passed,seconds=round(elapsed,2))
        except Exception as exc:
            return dict(label=m['label'],failure=type(exc).__name__+' '+str(getattr(exc,'status_code','') or ''))


def preset(kwargs,cfg,pruned=()):
    for k in ('temperature','top_p','max_tokens'):
        if cfg.get(k,'')!='' and k not in pruned:
            kwargs[k]=int(cfg[k]) if k=='max_tokens' else float(cfg[k])


class Route:
    def __init__(self,lab,cid,models,i,active,key,why):
        self.lab,self.cid,self.models,self.active,self.key=lab,cid,models,active,key
        cfg=lab.data['configs'].get(i,{})
        self.chain=[j for j in cfg.get('chain',[]) if j in models] if lab.data['fallback'] else []
        self.started=time.monotonic()
        self.success=False
        self.select(i,why)

    def select(self,i,why):
        m=self.models[i]
        self.i=i
        self.conn=m['conn'].copy()
        self.cfg=self.lab.data['configs'].get(i,{})
        self.window=int(self.lab.caps(m)['Context'][1] or 0)
        if self.cfg.get('max_tokens'):
            self.conn['max_tokens']=int(self.cfg['max_tokens'])
        self.display=dict(id=i,label=m['label'],task=self.key,why=why,token=uuid.uuid4().hex,ready=False)
        self.lab.last[self.cid]=self.display
        self.lab.w._chrome_dirty=True

    def connect(self):
        return self.lab.w._get_client() if self.i==self.active else client(self.lab.w,self.conn)

    def note(self,k,v):
        with self.lab.lock:
            measure(self.lab.row(self.i,self.key),k,v)

    def prepare(self,kwargs,win):
        preset(kwargs,self.cfg,{'max_tokens'})
        if win and self.cfg.get('trim'):
            budget=int(win*float(self.cfg['trim'])/100)
            kwargs['messages'],n=shorten(kwargs['messages'],budget)
            if n:
                self.display['trimmed']=n

    def fail(self,can_switch,exc):
        had_success=self.success
        self.success=False
        self.note('failures',1)
        if isinstance(exc,(ConnectionError,TimeoutError)) or type(exc).__name__ in ('APIConnectionError','APITimeoutError'):
            self.note('connections',1)
        if app.plan.is_plan(self.conn.get("server_url")):
            return False
        if can_switch and self.chain and not had_success:
            with self.lab.lock:
                self.select(self.chain.pop(0),'Fallback from '+self.display['label'])
            return True

    def record(self,usage,start,first,last,win,actual='',provider=''):
        self.success=True
        try:
            u=usage or {}
            if actual or provider:
                with self.lab.lock:
                    row=self.lab.row(self.i,self.key)
                    row['served']=' / '.join(str(v)[:180] for v in (actual,provider) if v)
            self.note('requests',time.time()-start)
            if first:
                self.note('ttft',first-start)
            n=number(u.get('completion_tokens'))
            p=number(u.get('prompt_tokens'))
            if first and last and last>first and n and n>1:
                self.note('speed',(n-1)/(last-first))
            if p is not None and win:
                self.note('context',100*p/win)
            self.note('input',p)
            self.note('output',n)
            self.note('prefill',u.get('prompt_per_second') or (u.get('timings') or {}).get('prompt_per_second'))
            cost=number(u.get('cost'))
            if cost is not None:
                self.note('reported',cost)
            elif n is not None and p is not None and all(number(self.cfg.get(k)) is not None for k in ('input','output')):
                cost=(n*float(self.cfg['output'])+p*float(self.cfg['input']))/1e6
                self.note('estimated',cost)
            self.note('cost',cost)
        except Exception:
            pass
