"""Lead-authored designs and acceptance of edit-agent work. No additional model calls."""
import ast
import hashlib
import json
import math
import os
from pathlib import Path
import re
from typing import NamedTuple

import reviewer

FIELD = 'lead_acceptance'
PREFIX = 'Lead design (JSON) '
TEXT = {'type': 'string'}
LIST = {'type': 'array', 'items': TEXT}
DESIGN = dict(type='object', required=['purpose','scope','checks'], properties={
    'purpose': dict(TEXT, description='Who needs this and what outcome matters?'),
    'scope': dict(LIST, description='Allowed project-relative files or directories, no globs.'),
    'checks': dict(LIST, description='1 to 8 observable success conditions, including relevant edge cases.'),
    'approach': dict(TEXT, description='Interfaces, design decisions, constraints and explicit steps for less capable workers.'),
    'existing_only': dict(type='boolean', description='Set true when new files are explicitly forbidden. Use inline tests in the private copy.'),
    'visual': dict(type='boolean', description='Require rendered or interactive evidence for visible changes.')})
ACCEPT = dict(type='object', required=['revision','observations','quality'], properties={
    'revision': dict(TEXT,description='Revision from the current check_agents report.'),
    'observations': dict(LIST,description='One independent observation per design check in order. Cite method and result.'),
    'quality': dict(TEXT,description='Why this serves the user, including tradeoffs and integration quality. '
                                     'Where scale matters, inspect repeated work and support performance claims '
                                     'with representative measurements.'),
    'visual': dict(TEXT,description='Which rendered states you inspected and what you observed.'),
    'resolution': dict(TEXT,description='Explain findings or incomplete reviews and how you independently checked them.')})

def schemas(tools):
    out=[]
    for tool in tools:
        fn=tool.get('function',{})
        name=fn.get('name')
        if name not in ('delegate_task','apply_agent_changes','message_agent'):
            out.append(tool)
            continue
        params=fn['parameters']
        props=dict(params['properties'])
        if name=='delegate_task':
            props['design']=DESIGN
            tasks=props['tasks']
            item=tasks['items']
            props['tasks']=dict(tasks,items=dict(item,properties=dict(item['properties'],design=DESIGN)))
            text=(' For each edit provide design. Keep architectural decisions and acceptance with the lead. '
                  'Use narrow assignments and explicit interfaces for unfamiliar or less capable workers. '
                  'For visual work set visual=true and specify the interactions and rendered states to inspect. '
                  'Account for the configured model and team role. Keep uncertain design decisions with the lead. '
                  'For risky assignments give interfaces, edge cases and a checkable example in approach. '
                  'Keep trivial fixes local. Read-only jobs need no design.')
        elif name=='message_agent':
            props['design']=DESIGN
            text=(' When changing requirements for an idle edit agent, include the complete updated '
                  'design with current purpose and checks, keeping the same file scope and any visual requirement. '
                  'For corrections under unchanged criteria omit design. Never supply design for a steer.')
        else:
            props['acceptance']=ACCEPT
            text=(' Lead acceptance required. Read check_agents and inspect the actual changes. '
                  'Use focused checks or existing verified results. Inspect rendered output for visible work. '
                  'If unmet, send concrete corrections via message_agent and review again. Never invent evidence. '
                  'Supply acceptance for the selected files only. After apply verify integration before declaring success. '
                  'For small function checks with run_shell, print the real resolved source path on its own line '
                  'immediately followed by one list of (input, actual result) pairs per file. Report public examples. Never print secrets.')
        out.append(dict(tool,function=dict(fn,description=fn.get('description','')+text,
                                            parameters=dict(params,properties=props))))
    return out

def encode(data):
    return json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(',',':'))

def text(value,label):
    if not isinstance(value,str) or not value.strip() or value.strip().lower().rstrip('.!') in ('ok','pass','passed','done','n/a','yes','todo','unknown','untested','not tested','not checked','skipped') or len(value)>1200:
        raise ValueError('Provide concrete '+label)
    return value.strip()

def entries(value,label):
    if not isinstance(value,list) or not 1<=len(value)<=8:
        raise ValueError('Supply 1 to 8 '+label)
    return [text(v,label) for v in value]

def assignment(task,design,limit):
    if not isinstance(design,dict):
        raise ValueError('Edit jobs need design with purpose, scope and checks')
    d=dict(purpose=text(design.get('purpose'),'purpose'),scope=entries(design.get('scope'),'paths'),
           checks=entries(design.get('checks'),'checks'),visual=design.get('visual',False))
    if type(d['visual']) is not bool:
        raise ValueError('visual must be boolean')
    if type(design.get('existing_only', False)) is not bool:
        raise ValueError('existing_only must be boolean')
    if design.get('existing_only') or ('existing_only' not in design and re.search(
            r'(?im)(?:^|[.!?]\s+)(?:no new files|do not create (?:any )?files)(?=[.,!]|$)'
            r'|\btest\b[^\n]{0,60}\binline\b[^\n]{0,100},\s*no other files(?=[.,!]|$)', task)):
        d['existing_only'] = True
    if design.get('approach'):
        d['approach']=text(design['approach'],'approach')
    for p in d['scope']:
        if any(c in p for c in '*?:\\') or any(x in ('','.','..') for x in p.split('/')):
            raise ValueError('Scope must contain relative files or directories without wildcards')
    guard = ('Use inline tests only. Do not create files, even temporarily or via shell. '
             'For Python prefer run_shell with python_inline=true. Example command on Windows:\n'
             'py -3.12 -B -c\nimport sys\nprint(sys.version)\n'
             'Use unquoted code and assert expected results. Print the module path on its own '
             'line on every check, including retries. If a test fails, check that assertion '
             'against the requirement and rerun the affected cases together.\n'
             if d.get('existing_only') else '')
    body=PREFIX+encode(d)+'\nReport observed results and gaps per check. Stay within scope.\n'+guard+task
    if len(body)>limit:
        raise ValueError('Shorten task and design or split the assignment')
    return body

def original(task):
    if isinstance(task,str) and task.startswith(PREFIX):
        try:
            data=json.loads(task.splitlines()[0][len(PREFIX):])
            assignment('',data,len(task)+200)
            return data
        except (ValueError,TypeError):
            pass
    return None

def restart_key(number, task, context, design):
    """Bind a saved worker card to its exact task, background and supervision."""
    data = encode([number, task, context or '', design])
    return hashlib.sha256(data.encode('utf8', 'surrogatepass')).hexdigest()


def restart_task(task, design):
    """A plain correction inherits the live design, even on a fresh conversation."""
    if not design or original(task) == design:
        return task
    # Do not infer a new file policy from the wording of a correction.
    spec = dict(design, existing_only=design.get('existing_only', False))
    restored = assignment(task, spec, len(task) + len(encode(spec)) + 1024)
    if original(restored) != design:
        raise ValueError('Cannot restore the current lead design')
    return restored


def first_review(job):
    """The finished first review of work that another reviewer still has, or None. The lead may use the work
    on the strength of it and hears the rest later. One that left code unchecked does not count."""
    review=job.review or {}
    early=review.get('early') or {}
    if (review.get('state')=='reviewing' and review.get('kind')=='changes'
            and early.get('task_no')==job.task_no and reviewer.complete(early['review'])):
        return early
    return None


def same_work(job):
    """What an accepted apply depends on. A second review that ends meanwhile does not change it."""
    return encode([job.uid,job.task_no,job.state,job.task,job.lead_design,(job.result.get('diff') or {}).get('lead_hashes')])


def inspect(job,require_review):
    if not job or job.state!='idle' or not getattr(job,'lead_design',None):
        raise ValueError('A completed live edit assignment with a lead design is required')
    if job.result.get('state')!='done' or not str(job.result.get('report') or '').strip():
        raise ValueError('Stopped, incomplete or capped job. Request a completed follow-up before applying')
    review=job.review or {}
    first=first_review(job)
    if review.get('state')=='reviewing' and not first:
        raise ValueError('Wait for reviewers to finish')
    if require_review and not first and (review.get('task_no')!=job.task_no or review.get('state')!='done'
                           or review.get('kind')!='changes'):
        raise ValueError('Request review of this edit via check_agents(review=...)')
    diff=job.result.get('diff') or {}
    if diff.get('stale') and not diff.get('lead_hashes'):
        raise ValueError('STALE BASE: project files changed outside this workspace. '
                         'Use a fresh assignment against the current files before applying.')
    if diff.get('error') or not diff.get('lead_hashes') or not job.report_text:
        raise ValueError('Missing report or change evidence')
    material=[job.chat_id,job.uid,job.task_no,job.task,job.lead_design,job.report_text,
              review.get('t'),review.get('round'),diff['lead_hashes']]
    return hashlib.sha256(encode(material).encode()).hexdigest()[:24]

def report(job,require_review,sink=None,applied=False):
    if not getattr(job,'lead_design',None):
        return ''
    if job.state in ('failed', 'cancelled', 'retired'):
        return ('This assignment is closed. It cannot receive messages or produce an acceptance '
                'revision. Check the cause and any private edits before deciding whether to '
                'finish locally or start a fresh assignment.')
    try:
        revision=inspect(job,require_review)
    except ValueError as exc:
        return 'Lead acceptance pending. '+str(exc)
    if isinstance(sink, ApplySink) and sink.cid == job.chat_id:
        _watch_candidates(sink, job, revision)
    worker = {p: details for p in job.lead_design['scope'][:4]
              if (details := _worker_events(job, p, job.result['diff']['lead_hashes'].get(p)))}
    return ('Lead acceptance revision '+revision+'\n'+encode(job.lead_design)+
            f'\nAgent ID {job.id} (use for tools), job ID {job.uid}, task {job.task_no}.'+
            ('\nWorker Python observations (verify independently): '
             + encode(worker) +
             '\ntask_block_lines marks direct input matching those assignment lines (1-based, '
             'line endings normalized). Attribute unverified details to the worker.'
             if worker else '')+
            ('\n' if applied else '\nReview each criterion yourself. Use message_agent for corrections or provide acceptance with apply_agent_changes. ')+
            'If requirements change, send the revised design in message_agent with the same scope. '
            'In the final report stick to observed results and recorded actions. Avoid blanket claims '
            'about unrelated activity or checks you cannot verify.')

def assess(job,require_review,decision):
    revision=inspect(job,require_review)
    if not isinstance(decision,dict) or decision.get('revision')!=revision:
        raise ValueError('Read the latest check_agents report and provide acceptance for that revision')
    d=job.lead_design
    obs=entries(decision.get('observations'),'observations')
    if len(obs)!=len(d['checks']) or len(set(obs))!=len(obs):
        raise ValueError('Address every check in order')
    text(decision.get('quality'),'quality assessment')
    if d['visual']:
        text(decision.get('visual'),'rendered evidence')
    first=first_review(job)
    record=job.review or {}
    if record.get('error') or not all(map(reviewer.settled,[first['review']] if first else record.get('reviews') or [])):
        text(decision.get('resolution'),'review disposition')
    return revision


def preview(job,decision):
    lines=['Lead assessment '+decision['revision'],job.lead_design['purpose']]
    for check,observation in zip(job.lead_design['checks'],decision['observations']):
        lines.extend(['- '+check,'  '+observation])
    for key in ('quality','visual','resolution'):
        if decision.get(key):
            lines.append(key.title()+' — '+str(decision[key]))
    return '\n'.join(lines)


def approve(job,require_review,decision,plan):
    revision=assess(job,require_review,decision)
    d=job.lead_design
    hashes=job.result['diff']['lead_hashes']
    selected={n:plan.get('candidate_hashes',{}).get(n,'') for n,_,p in plan['writes']}
    selected.update({n:None for n in plan['deletes']})
    if plan['error'] or plan['refused'] or not selected:
        raise ValueError(plan['error'] or (str(plan['refused']) if plan['refused'] else 'No changes left to apply'))
    for n,h in selected.items():
        if d.get('existing_only') and plan.get('base_hashes',{}).get(n) is None:
            raise ValueError('New files forbidden for this assignment: '+n)
        if not any(n==p or n.startswith(p+'/') for p in d['scope']):
            raise ValueError('Outside assigned scope: '+n)
        if n not in hashes or h=='' or hashes[n]!=h:
            raise ValueError('Unreported or changed file: '+n)
    return revision


# Evidence belongs to this turn. Only retain fingerprints of code and observations.
# Reconstruct from the frozen review file and the user-visible examples only.
MAX_RECEIPTS = 12
_PART = re.compile(rb'[a-zA-Z0-9_\x80-\xff]+|[ \t]+|\r\n|.', re.S)


class ApplySink(NamedTuple):
    """Turn-local containers shared with a tool worker. Dispatch number is per invocation."""
    cid: str
    rows: list
    candidates: dict
    dispatch: int
    reports: set | None = None
    references: dict | None = None
    request: str = ''
    drafts: dict | None = None


def write_issue(design, workspace, path):
    """Check explicit existing-file assignments after the normal workspace path gate."""
    if not design or not design.get('existing_only'):
        return ''
    try:
        target = Path(path)
        rel = target.resolve(strict=True).relative_to(Path(workspace).resolve(strict=True))
        if target.is_file() and any(rel == Path(p) or Path(p) in rel.parents for p in design['scope']):
            return ''
    except (OSError, RuntimeError, ValueError, TypeError):
        pass
    return ('ERROR: This assignment permits only existing files in scope. Run tests inline '
            'without creating a helper, for example python -B -c with in-memory code.')


_SOURCE_NAME = re.compile(r'(?<![\w./\\-])[A-Za-z0-9_][\w.-]{0,79}\.(?:py|js|ts|tsx|jsx|css|html|go|rs|java|cpp|cs)\b')


def _source_hash(path, limit=65536):
    try:
        if path.is_absolute() and path.resolve(strict=True) == path and path.is_file():
            with path.open('rb') as f:
                data = f.read(limit + 1)
            if len(data) <= limit and b'\0' not in data:
                return hashlib.sha256(data).hexdigest()
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def capture_sources(sink, specs, safe_path):
    """Before hiring, hash only explicitly named, small source files in validated folders."""
    if not isinstance(sink, ApplySink) or sink.references is None:
        return
    for spec in specs:
        if spec['mode'] != 'edit' or not spec['folder']:
            continue
        for m in _SOURCE_NAME.finditer(sink.request[:6000]):
            if len(sink.references) >= 12:
                return
            path = Path(spec['folder']) / m.group()
            if path not in sink.references:
                sink.references[path] = None
                try:
                    if safe_path(str(path)) == path:
                        sink.references[path] = _source_hash(path)
                except (OSError, ValueError, RuntimeError):
                    pass


def matching_sources(references, root, prefix, changes):
    """An endpoint comparison only. Never infer intervening activity or expose file contents."""
    if not prefix or not references:
        return {}
    folder = Path(root) / prefix
    changed = {Path(root) / c['rel'] for c in changes}
    return {p.name: h for p, h in references.items()
            if h and p.parent == folder and p not in changed and _source_hash(p) == h}


def _watch_candidates(sink, job, revision):
    """Watch only small files reported by this chat's completed supervised edit job."""
    ws = Path(getattr(job, 'ws_path', '') or '')
    if not ws.is_absolute():
        return
    hashes = job.result['diff']['lead_hashes']
    scope = job.lead_design['scope']
    for path, (_, proof) in list(sink.candidates.items()):
        uid, task, prior = proof['identity'][:3]
        if uid == job.uid and (task != job.task_no or prior != revision):
            sink.candidates.pop(path, None)
    for rel, digest in hashes.items():
        if len(sink.candidates) >= MAX_RECEIPTS:
            break
        if (not digest or not rel or Path(rel).anchor or '..' in Path(rel).parts
                or not any(rel == p or rel.startswith(p + '/') for p in scope)
                or any(item and item[2]['job'] == job.uid and item[2]['accepted'] == revision
                       and item[1] == rel for item in sink.rows)):
            continue
        path = ws / rel
        identity = (job.uid, job.task_no, revision, rel, digest)
        old = sink.candidates.get(path)
        if not old or old[1]['identity'] != identity:
            review = job.review or {}
            status = 'none'
            if review.get('task_no') == job.task_no and review.get('kind') == 'changes':
                status = ('incomplete' if review.get('state') != 'done' else
                          'done' if all(map(reviewer.complete, review['reviews'])) and not review['error'] else 'partial')
            sink.candidates[path] = (digest, dict(identity=identity, checks=[], status=status))


def _fingerprint(value):
    return hashlib.sha256(value).digest()


def _parts(data):
    if not data or len(data) > 2048 or b'\0' in data:
        return []
    parts = _PART.findall(data)
    return [_fingerprint(p) for p in parts] if len(parts) <= 512 else []


def _rewritten(data, parts, digest):
    """Recover changed lines only if every word, separator and byte is accounted for."""
    if not parts:
        return None
    vocabulary = {_fingerprint(p): p for p in _PART.findall(data)}
    source = b''.join(vocabulary.get(key, b'') for key in parts)
    if hashlib.sha256(source).hexdigest() == digest:
        try:
            return source.decode('utf8')
        except UnicodeDecodeError:
            return None


def _verdict(review):
    """One review for the apply records: how it ended, in numbers. Never a name or a word of it."""
    out = dict(role=review['pick'] or 'reviewer', verdict='failed')
    if review['state'] == 'failed':
        return out
    found = {k: n for k, n in reviewer.counts(review).items() if n and k != 'total'}
    out['verdict'] = ('own words' if review['state'] == 'own_words' else 'partial' if review['all_checked'] == 'no' else
                      'findings' if found else 'no findings' if reviewer.complete(review) else 'unconfirmed')
    return dict(out, **found, **(dict(unseen=len(review['not_visible'])) if review['not_visible'] else {}))


def record_apply(sink, job, revision, plan, rel, digest, data):
    if not sink or sink[0] != job.chat_id:
        return
    rows = sink[1]
    if len(rows) >= MAX_RECEIPTS:
        if len(rows) == MAX_RECEIPTS:
            rows.append(None)
        return
    review = job.review or {}
    current = review.get('task_no') == job.task_no and review.get('kind') == 'changes'
    reviews = review.get('reviews') or [] if current else []
    failed = sum(r['state'] == 'failed' for r in reviews)
    row = dict(agent=job.id, job=job.uid, task=job.task_no, accepted=revision,
               round=review.get('round') if current else None,
               review=review.get('state') if current else 'none',
               partial=len(reviews) - failed - sum(map(reviewer.complete, reviews)), failed=failed,
               before=plan['base_hashes'][rel], after=digest)
    if isinstance(sink, ApplySink) and revision in (sink.reports or ()):
        row['check_agents'] = True
    if plan.get('assessment'):
        row['assessment'] = plan['assessment']
    if current and review.get('error'):
        row['review'] = 'error'
    early = first_review(job)
    if early:                                    # accepted on the first review, another one is still running
        row.update(round=early['round'], review='first of %d done' % (1 + len(early['waiting'])), verdicts=[_verdict(early['review'])])
    if current and row['review'] == 'done':
        if review.get('attempts'):
            row['attempts'] = review['attempts']
        if type(review.get('explicit')) is bool:
            row['requested'] = 'explicit' if review['explicit'] else 'automatic'
        row['verdicts'] = [_verdict(r) for r in reviews]
    hire = getattr(job, 'delegation', None)
    if isinstance(hire, tuple) and len(hire) == 5:
        mode, validated, count, absolute, exact = hire
        if not validated:
            folder = 'default'
        elif Path(validated) != Path(plan['base']):
            folder = 'mismatch'
        else:
            folder = 'absolute_match' if absolute else 'resolved_match'
        row['delegate_task'] = dict(mode=mode, folder=folder, jobs=count,
                                    exact_argument=bool(validated and exact and folder != 'mismatch'))
    # Recover small intermediate versions only when they can be reconstructed
    # exactly from lines already visible to the reviewer.
    lines = data.splitlines(keepends=True) if data and len(data) <= 8192 else []
    hashes = [hashlib.sha256(line).digest() for line in lines] if len(lines) <= 128 else []
    proof = dict(parts=_parts(data), checks=[], private=[])
    if (isinstance(hire, tuple) and len(hire) == 5 and job.task_no == 1
            and isinstance(getattr(job, 'hire_batch', None), str) and job.hire_batch
            and isinstance(getattr(job, 'name', None), str)):
        # Keep the raw name and timestamps out of the transmitted record. A name
        # may be echoed only if the user or lead already used it in public text.
        proof['hire'] = (job.hire_batch, job.uid, _fingerprint(job.name.encode('utf8')),
                         job.started, job.finished, bool(plan.get('empty_snapshot')))
    proof['worker'] = [(dict(e, _worker=True), []) for e in _worker_events(job, rel, digest)]
    if isinstance(sink, ApplySink) and digest and sink.candidates:
        candidate = sink.candidates.pop(Path(getattr(job, 'ws_path', '') or '') / rel, None)
        if candidate and candidate[1]['identity'] == (job.uid, job.task_no, revision, rel, digest):
            # Take an immutable snapshot of which observations finished before this write.
            proof['private'] = list(candidate[1]['checks'])
            if sink.drafts:
                draft = sink.drafts.get((job.uid, rel))
                if draft and draft['task'] + 1 == job.task_no:
                    proof['draft'] = draft
    rows.append((plan['base'], rel, row, hashes, proof))


def _line_map(data, hashes, digest):
    if hashlib.sha256(data).hexdigest() == digest:
        return 'final'
    lines = data.splitlines(keepends=True)
    found = []
    for i, line in enumerate(lines, 1):
        if hashlib.sha256(line).digest() == hashes[len(found)]:
            found.append(i)
            if len(found) == len(hashes):
                if hashlib.sha256(b''.join(lines[n-1] for n in found)).hexdigest() == digest:
                    return found
                break
    return None


def review_receipts(rows, root, folder, changes, observations=None):
    """Return bounded evidence for matching review files and an optional scratch prefix."""
    if not rows or not root:
        return '', ''
    try:
        root = Path(root).resolve()
    except (OSError, RuntimeError):
        return '', ''
    visible = {c['rel'] for c in changes if not c.get('binary') and not c['rel'].startswith('_outside/')}
    lines, folders, covered = [], set(), set()
    shared = {}
    incomplete = False
    for index, item in enumerate(rows):
        if item is None:
            incomplete = True
            continue
        base, rel, row, hashes, proof = item
        try:
            origin = Path(base).resolve()
            parent = origin.relative_to(root).as_posix()
            name = (origin / rel).relative_to(root).as_posix()
            if name not in visible or len(name) > 360 or '..' in Path(name).parts:
                incomplete = True
                continue
            summary = dict(row, file=name)
            if 'delegate_task' in row:
                summary['delegate_task'] = dict(row['delegate_task'], apply_base=parent)
            if hashes:
                after = Path(folder) / 'after' / name
                if (after.is_file() and after.resolve().is_relative_to((Path(folder).resolve() / 'after'))
                        and after.stat().st_size <= 32768):
                    data = after.read_bytes()
                    mapping = _line_map(data, hashes, row['after'])
                    if mapping:
                        summary['after_lines'] = mapping
                    elif proof['parts']:
                        # Only link adjacent writes to this file with an unbroken chain to final.
                        chain = [r[2] for r in rows[index:] if r and r[:2] == (base, rel)]
                        if (len(chain) > 1 and chain[-1]['after'] == hashlib.sha256(data).hexdigest()
                                and all(a['after'] == b['before'] for a,b in zip(chain, chain[1:]))):
                            rebuilt = _rewritten(data, proof['parts'], row['after'])
                            if rebuilt:
                                summary['reconstructed'] = rebuilt
            if proof.get('followup'):
                summary['next_task'] = proof['followup']
            # A multi-file Apply has one review. Keep each file's own hashes and checks.
            common = {k: summary[k] for k in ('verdicts', 'delegate_task', 'attempts', 'requested',
                                              'check_agents', 'assessment')
                      if k in summary}
            if common:
                key = (row['job'], row['task'], row['round'], row['accepted'], encode(common))
                if key in shared:
                    for k in common:
                        del summary[k]
                    summary['same_review_as_row'] = shared[key]
            line = encode(summary)
            if 'reconstructed' in summary and sum(map(len, lines)) + len(line) > 3600:
                del summary['reconstructed']
                line = encode(summary)
            if sum(map(len, lines)) + len(line) > 4800:
                incomplete = True
                break
            if observations is not None and (proof['private'] or proof['checks'] or proof.get('worker') or proof.get('draft') or proof.get('hire')):
                events = proof['private'] + proof['checks'] + proof.get('worker', [])
                if proof.get('hire'):
                    events.append((dict(_hire=proof['hire']), []))
                if proof.get('draft'):
                    events.append((dict(_draft=proof['draft']), []))
                observations[len(lines)] = events
            if common:
                shared.setdefault(key, len(lines) + 1)
            lines.append(line)
            folders.add(parent)
            covered.add(name)
        except (OSError, ValueError, RuntimeError):
            incomplete = True
    if not lines:
        return '', ''
    if incomplete:
        lines.append('Some records omitted. Do not infer coverage for missing writes.')
    prefix = ''
    if not incomplete and len(folders) == 1 and covered == {c['rel'] for c in changes}:
        parent = next(iter(folders))
        if parent != '.' and '..' not in Path(parent).parts:
            prefix = parent + '/'
    return '\n'.join(lines), prefix


def note_followup(sink, job):
    """Called at the actual idle -> queued transition, never on rejected requests or steers."""
    if sink and sink[0] == job.chat_id:
        if isinstance(sink, ApplySink):
            for path, (_, proof) in list(sink.candidates.items()):
                uid, task, revision, rel, _ = proof['identity']
                if uid != job.uid:
                    continue
                sink.candidates.pop(path, None)
                # Only the immediately preceding task, never a source of approval.
                key = (uid, rel)
                if (sink.drafts is None or task + 1 != job.task_no
                        or revision not in (sink.reports or ())
                        or (key not in sink.drafts and len(sink.drafts) >= MAX_RECEIPTS)
                        or any(r and r[1] == rel and r[2]['job'] == uid
                               and r[2]['task'] == task for r in sink.rows)):
                    continue
                checks = [e for e, _ in proof['checks'] if 'exit' in e]
                sink.drafts[key] = dict(task=task, revision=revision, review=proof['status'],
                                        checks_seen=len(checks), shortened=len(checks) < len(proof['checks']),
                                        nonzero_seen=sum(e['exit'] != 0 for e in checks),
                                        dispatches=[e['dispatch'] for e in checks if e.get('dispatch')])
                sizes = {str(e['dispatch']): e['mapped_input_sizes'] for e in checks
                         if e.get('dispatch') and e.get('mapped_input_sizes')}
                if sizes:
                    sink.drafts[key]['draft_mapped_sizes'] = sizes
        for item in sink[1]:
            if item and item[2]['job'] == job.uid and item[2]['task'] == job.task_no - 1:
                item[4]['followup'] = job.task_no


def _checked_bytes(path, digest, limit):
    try:
        if path.is_absolute() and path.resolve(strict=True) == path and path.is_file():
            with path.open('rb') as f:
                data = f.read(limit + 1)
            if len(data) <= limit and hashlib.sha256(data).hexdigest() == digest:
                return data
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def worker_before(job):
    """Only explicit small Python files, in this supervised worker's own workspace."""
    pending = {}
    if not getattr(job, 'lead_design', None) or not job.ws_path:
        return pending
    base = Path(job.ws_path)
    if not base.is_absolute():
        return pending
    records = getattr(job, 'worker_checks', {})
    if records.get('task') != job.task_no:
        records = job.worker_checks = dict(task=job.task_no, files={})
    for rel in job.lead_design['scope'][:4]:
        path = base / rel
        if (not rel.endswith('.py') or Path(rel).anchor or '..' in Path(rel).parts
                or not path.is_relative_to(base)):
            continue
        digest = _source_hash(path, 8192)
        if not digest:
            continue
        files = records['files']
        if files.get(rel, {}).get('digest') != digest:
            files[rel] = dict(is_worker=True, digest=digest, checks=[])
        pending[path] = (digest, files[rel])
    return pending


def _worker_events(job, rel, digest):
    evidence = getattr(job, 'worker_checks', {})
    if not digest or evidence.get('task') != job.task_no:
        return []
    item = evidence['files'].get(rel, {})
    if item.get('digest') != digest:
        return []
    return [dict(e) for e, _ in item['checks']]


def before_shell(sink):
    """Only consider this turn's reviewed candidates and latest applied files."""
    pending = dict(sink.candidates) if isinstance(sink, ApplySink) else {}
    for item in (sink[1] if sink else ()):
        if not item:  # overflow could hide a newer write
            return {}
        base, rel, row, _, proof = item
        pending[Path(base) / rel] = (row['after'], proof)
    return {p: (digest, proof) for p, (digest, proof) in pending.items()
            if digest and not proof.get('followup') and _checked_bytes(p, digest, 8192) is not None}


_ATOM = re.compile(r'[-+.\w:]{1,64}')
_RUNNER = re.compile(
    r'^(?:cd(?: /d)? [^&|\r\n]+&&\s*)?(py(?:thon[0-9.]*)?|node|pytest)(?:\.exe)?'
    r'((?: +(?:-\d\.\d{1,2}|-B|-m|pytest|-c))*)(?=\s|$)', re.I)


def _examples(stdout, *, opaque=False):
    """Keep bounded fingerprints. Structured input tuples are equality-only. No free-form stdout or stderr."""
    def atom(value):
        if opaque and isinstance(value, (tuple, list)):
            if not 1 <= len(value) <= 8 or any(type(x) not in (str, int, float, bool) for x in value):
                raise ValueError
            # Never recover composite inputs, even if individual values are public.
            parts = [(type(x).__name__, atom(x)[1].hex()) for x in value]
            return 'opaque', _fingerprint(encode([type(value).__name__, parts]).encode())
        if opaque and type(value) is int and 64 < len(str(value)) <= 256:
            return 'opaque', _fingerprint(b'int:' + str(value).encode())
        if (opaque and type(value) is str and len(value) <= 128 and value.isprintable()
                and not _ATOM.fullmatch(value)):
            # Equality only. This fingerprint can never be used to recover text.
            return 'opaque', _fingerprint(b'\0'+value.encode())
        if type(value) not in (str, int, float, bool) or not _ATOM.fullmatch(str(value)):
            raise ValueError
        if type(value) is float and not math.isfinite(value):
            raise ValueError
        return type(value).__name__, _fingerprint(str(value).encode())
    result = []
    for line in stdout.splitlines()[:24]:
        line = line.strip()
        if not line.startswith('[') or len(line) > 2048 or line.count('[') + line.count('(') > (33 if opaque else 17):
            continue
        try:
            pairs = ast.literal_eval(line)
            if isinstance(pairs, list) and 1 <= len(pairs) <= 16:
                if all(isinstance(p, (list, tuple)) and len(p) == 2 for p in pairs):
                    result.extend([(atom(p[0]), atom(p[1])) for p in pairs])
        except (ValueError, TypeError, SyntaxError, RecursionError, OverflowError):
            continue
    return result[:16]


def _python_shape(command):
    """Report syntax, never expressions, literals, identifiers or a claim about execution."""
    if len(command) > 8192:
        return {}
    match = re.fullmatch(
        r"""(?:cd(?: /d)? [^&|\r\n]+&&\s*)?py(?:thon[0-9.]*)?(?:\.exe)?"""
        r"""(?: +(?:-\d\.\d{1,2}|-B))* +-c +(?P<q>["'])(?P<code>.+)(?P=q)""",
        command.strip(), re.I | re.S)
    if not match:
        return {}
    return _source_shape(match['code'])


def _literal_size(it):
    """Size of a literal finite input, never a count of executed checks."""
    if isinstance(it, (ast.Tuple, ast.List)) and not any(isinstance(v, ast.Starred) for v in it.elts):
        return len(it.elts)
    if (isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == 'range'
            and not it.keywords and 1 <= len(it.args) <= 3):
        try:
            args = [ast.literal_eval(v) for v in it.args]
            if all(type(v) is int for v in args):
                return len(range(*args))
        except (ValueError, OverflowError, RecursionError):
            pass
    return 0


def _comparison_assert(stmt):
    if not isinstance(stmt, ast.Assert):
        return False
    test = stmt.test
    return isinstance(test, ast.Compare) or (
        isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And)
        and all(isinstance(v, ast.Compare) for v in test.values))


def _file_digest_assert(test, guard_names=None):
    """Recognize a comparison shape only. Do not keep the path or expected digest."""
    if len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq if guard_names is None else ast.NotEq):
        return False
    actual, expected = test.left, test.comparators[0]
    if not (isinstance(expected, ast.Constant) and isinstance(expected.value, str)
            and re.fullmatch(r'[a-fA-F0-9]{64}', expected.value)):
        return False

    if guard_names is not None and isinstance(actual, ast.Name):
        return actual.id in guard_names
    return _file_digest_call(actual)


def _file_digest_call(actual):
    def method(call, name, argc):
        return (isinstance(call, ast.Call) and len(call.args) == argc and not call.keywords
                and isinstance(call.func, ast.Attribute) and call.func.attr == name)

    if not method(actual, 'hexdigest', 0):
        return False
    digest = actual.func.value
    return (method(digest, 'sha256', 1) and isinstance(digest.func.value, ast.Name)
            and digest.func.value.id == 'hashlib' and method(digest.args[0], 'read_bytes', 0))


def _source_shape(source, *, direct=False):
    if len(source) > 8192:
        return {}
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError, OverflowError):
        return {}
    shape = {}
    count = sum(isinstance(n, ast.Assert) for n in tree.body)
    if count:
        shape['assert_statements'] = count
    def resolved(arg):
        return (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                and arg.func.attr == 'resolve' and isinstance(arg.func.value, ast.Call)
                and any(isinstance(p, ast.Attribute) and p.attr == '__file__'
                        for p in arg.func.value.args))
    if direct and '\n' in source.strip():
        shape['multiline'] = True
    aliases = set()
    bindings = {}
    literal_sizes, mapped_from = {}, {}
    digest_names = set()
    if direct:
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                bindings[node.id] = bindings.get(node.id, 0) + 1
    for n in tree.body:
        if direct and isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            name = n.targets[0].id
            aliases.discard(name)
            if bindings[name] == 1:
                if _file_digest_call(n.value):
                    digest_names.add(name)
                if resolved(n.value):
                    aliases.add(name)
                size = _literal_size(n.value)
                if 0 < size <= 10000:
                    literal_sizes[name] = size
                if isinstance(n.value, ast.ListComp) and len(n.value.generators) == 1:
                    gen = n.value.generators[0]
                    if (not gen.ifs and not gen.is_async and isinstance(gen.iter, ast.Name)
                            and gen.iter.id in literal_sizes):
                        mapped_from[name] = gen.iter.id
            continue
        if (direct and isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
                and len(n.body) == 1 and isinstance(n.body[0], ast.Raise)
                and _file_digest_assert(n.test, digest_names)):
            shape['file_sha256_guard'] = True
        if direct and isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
            call = n.value
            if (isinstance(call.func, ast.Attribute) and call.func.attr == 'run_path'
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == 'runpy'
                    and len(call.args) == 1 and any(k.arg == 'run_name' and isinstance(k.value, ast.Constant)
                    and k.value.value == '__main__' for k in call.keywords)):
                shape['run_path_main'] = True
        if direct and isinstance(n, ast.Assert) and isinstance(n.test, ast.Compare):
            if _file_digest_assert(n.test):
                shape['file_sha256_assert'] = True
            if len(n.test.ops) == 1 and isinstance(n.test.ops[0], ast.Eq):
                a, b = n.test.left, n.test.comparators[0]
                if isinstance(a, ast.Name) and isinstance(b, ast.Name):
                    for output, source_name in ((a.id, b.id), (b.id, a.id)):
                        if (mapped_from.get(output) == source_name
                                and len(shape.get('mapped_input_sizes', ())) < 4):
                            shape.setdefault('mapped_input_sizes', []).append(literal_sizes[source_name])
            if any(resolved(v) or isinstance(v, ast.Name) and v.id in aliases
                   for v in [n.test.left, *n.test.comparators]):
                shape['path_comparison'] = True
        if direct and isinstance(n, ast.For) and any(
                isinstance(v, ast.Compare) for stmt in n.body for v in ast.walk(stmt)):
            shape['loop_comparison'] = True
            if any(_comparison_assert(stmt) for stmt in n.body):
                shape['loop_assert'] = True
                size = _literal_size(n.iter)
                if 0 < size <= 10000 and len(shape.get('loop_assert_sizes', ())) < 4:
                    shape.setdefault('loop_assert_sizes', []).append(size)
        if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                and isinstance(n.value.func, ast.Name) and n.value.func.id == 'print'):
            continue
        for arg in n.value.args:
            if resolved(arg) or isinstance(arg, ast.Name) and arg.id in aliases:
                shape['prints_resolved_file'] = True
    return shape


def _task_block_lines(task, source):
    """Locate a unique whole block, without retaining assignment or command text."""
    if (not isinstance(task, str) or len(task) > 32000
            or not isinstance(source, str) or len(source) > 8192):
        return None
    text = task.replace('\r\n', '\n')
    code = source.replace('\r\n', '\n').removesuffix('\n')
    if ('\r' in code or code != code.strip('\n')
            or sum(bool(line.strip()) for line in code.split('\n')) < 2):
        return None
    padded = '\n' + text + '\n'
    needle = '\n' + code + '\n'
    pos = padded.find(needle)
    if pos < 0 or padded.find(needle, pos + 1) >= 0:
        return None
    before = padded[:pos].rpartition('\n')[2].strip()
    after = padded[pos + len(needle):].partition('\n')[0].strip()
    if (before or after) and not (before in ('```', '```py', '```python') and after == '```'):
        return None
    first = padded.count('\n', 0, pos) + 1
    return [first, first + code.count('\n')]


def _named_tables(stdout, matched):
    """Only accept a one-to-one path/table sequence in bounded lead output.

    Do not infer ownership from the order of a joint import or a shared table.
    Other plain output after the tables is allowed (e.g. a final directory list).
    """
    if not 2 <= len(matched) <= 8:
        return {}
    targets = {os.path.normcase(str(p)): p for p, _, _ in matched}
    lines = stdout.splitlines()
    if len(lines) > 24 or len(targets) != len(matched):
        return {}
    tables = {}
    for i, line in enumerate(lines):
        key = os.path.normcase(line.strip())
        if key not in targets:
            if (not i or os.path.normcase(lines[i - 1].strip()) not in targets) and _examples(line, opaque=True):
                return {}  # an additional unlabelled table makes ownership ambiguous
            continue
        path = targets[key]
        if path in tables or i + 1 == len(lines):
            return {}
        pairs = _examples(lines[i + 1], opaque=True)
        if not pairs:
            return {}
        tables[path] = pairs
    return tables if len(tables) == len(matched) else {}


def after_shell(pending, command, process, dispatch=0, *, inline_source=None, worker_task=None):
    """Record completed commands whose output names an unchanged tracked file.

    This is an observation of a subprocess. Output can be forged, and a command can
    change and restore a file. Never treat observations as an automatic pass.
    """
    if not pending or getattr(process, 'orphaned_pipe', False):
        return
    stdout = process.stdout or ''
    if not isinstance(stdout, str) or len(stdout) > 8192:
        return
    runner = _RUNNER.match(command.strip()[:512])
    names = [os.path.normcase(line.strip()) for line in stdout.splitlines()]
    matched = []
    for path, (digest, proof) in pending.items():
        target = os.path.normcase(str(path))
        if target in names or any(n.startswith(target + ' [') and n.endswith(']') for n in names):
            matched.append((path, digest, proof))
    shape = {}
    if matched and (dispatch or inline_source is not None):
        shape = (_source_shape(inline_source, direct=True) if inline_source is not None
                 else _python_shape(command))
    tables = (_named_tables(stdout, matched) if dispatch and inline_source is not None
              and all(not p.get('is_worker') for _, _, p in matched) else {})
    for path, digest, proof in matched:
        if proof.get('followup') or _checked_bytes(path, digest, 8192) is None:
            continue
        event = dict(exit=process.returncode, stderr=bool((process.stderr or '').strip()))
        if dispatch:
            event['dispatch'] = dispatch
        if dispatch or proof.get('is_worker'):
            event.update(shape)
        if proof.get('is_worker') and not dispatch:
            block = _task_block_lines(worker_task, inline_source)
            if block:
                event['task_block_lines'] = block
        if 'identity' in proof:
            event['_private'] = True
        if runner:
            event['invocation'] = ' '.join(''.join(runner.groups()).split())[:64]
        checks = proof['checks']
        if len(checks) < 3:
            examples = (_examples(stdout, opaque=inline_source is not None)
                        if len(matched) == 1 and not proof.get('is_worker') else tables.get(path, []))
            if path in tables:
                event['path_table'] = True
            if examples and inline_source is not None:
                event['captured_pairs'] = len(examples)
            checks.append((event, examples))
        elif proof.get('is_worker'):
            # Keep the first observation and the two newest. Count hidden failures
            # separately so a successful probe cannot erase a failed test.
            if len(checks) == 3:
                checks.insert(1, (dict(omitted=0, nonzero_exits=0), []))
            totals = checks[1][0]
            totals['omitted'] += 1
            totals['nonzero_exits'] += int(checks[2][0]['exit'] != 0)
            checks[2:] = [checks[3], (event, [])]
        elif len(checks) == 3:
            omitted = dict(omitted=True)
            if 'identity' in proof:
                omitted['_private'] = True
            checks.append((omitted, []))


def show_checks(receipts, observations, public):
    """Only disclose observed pairs whose two values already appear in the review prompt."""
    words = {_fingerprint(w.encode()): w for token in re.findall(r'[-+.\w:]+', public)
             for w in (token, token.rstrip('.:')) if 0 < len(w) <= 64}
    def recover(atom):
        kind, key = atom
        value = words[key]
        return value if kind == 'str' else ast.literal_eval(value)
    lines = receipts.split('\n')
    workers, drafts, hires = {}, {}, {}
    for index, checks in observations.items():
        row = json.loads(lines[index])
        before, events = [], []
        for event, examples in checks:
            data = dict(event)
            if '_hire' in data:
                hires[index] = data['_hire']
                continue
            if '_draft' in data:
                drafts[index] = data['_draft']
                continue
            if data.pop('_worker', False):
                workers.setdefault(index, []).append(data)
                continue
            if data.pop('_private', False):
                # A private copy contributes no paths, command text or output values.
                # Only compare nonempty fingerprints against the same file's later checks.
                for post, values in checks:
                    if (examples and examples == values and not post.get('_private')
                            and post.get('dispatch', 0) > data.get('dispatch', 0)):
                        data['same_examples_as'] = post['dispatch']
                        break
                before.append(data)
                continue
            pairs = [[recover(a), recover(b)] for a,b in examples
                     if 'opaque' not in (a[0], b[0]) and a[1] in words and b[1] in words]
            if pairs:
                data['observed_pairs'] = pairs
            events.append(data)
        if before:
            row['shell_before_apply'] = before
        if events:
            row['shell_after_apply'] = events
        line = encode(row)
        if sum(map(len, lines)) - len(lines[index]) + len(line) > 6800:
            for item in events:
                item.pop('observed_pairs', None)
            line = encode(row)
        if sum(map(len, lines)) - len(lines[index]) + len(line) <= 6800:
            lines[index] = line
    # Preserve priority for the original Apply records and lead observations.
    for index, events in workers.items():
        line = encode(dict(json.loads(lines[index]), worker_shell=events))
        if sum(map(len, lines)) - len(lines[index]) + len(line) <= 6800:
            lines[index] = line
    for index, (batch, uid, name, start, end, empty) in hires.items():
        facts = {}
        if name in words:
            facts['worker'] = words[name]
        if empty:
            facts['snapshot_files'] = 0
        for other, (group, peer, _, a, b, _) in hires.items():
            if group == batch and peer != uid and min(start, a) > 0 and max(start, a) < min(end, b):
                facts['overlap_row'] = other + 1
                break
        if facts:
            line = encode(dict(json.loads(lines[index]), **facts))
            if sum(map(len, lines)) - len(lines[index]) + len(line) <= 6800:
                lines[index] = line
    # History yields to all current-revision evidence under the existing prompt cap.
    for index, draft in drafts.items():
        summary = {k:v for k,v in draft.items() if k != 'draft_mapped_sizes'}
        line = encode(dict(json.loads(lines[index]), superseded_draft=summary))
        if sum(map(len, lines)) - len(lines[index]) + len(line) <= 6800:
            lines[index] = line
    for index, draft in drafts.items():
        if 'draft_mapped_sizes' in draft and 'superseded_draft' in json.loads(lines[index]):
            line = encode(dict(json.loads(lines[index]), superseded_draft=draft))
            if sum(map(len, lines)) - len(lines[index]) + len(line) <= 6800:
                lines[index] = line
    return '\n'.join(lines)


def shell_coverage(receipts, count):
    """Count only distinct dispatches visible in the bounded, rendered records."""
    matched = set()
    for line in receipts.split('\n'):
        if not line.startswith('{'):
            continue
        row = json.loads(line)
        for key in ('shell_before_apply', 'shell_after_apply'):
            matched.update(e['dispatch'] for e in row.get(key, ()) if 0 < e.get('dispatch', 0) <= count)
        matched.update(n for n in row.get('superseded_draft', {}).get('dispatches', ()) if 0 < n <= count)
    return f'{len(matched)} of {count} lead shell dispatches linked to files. {count-len(matched)} unmatched.'


def focused_source(folder, hashes):
    """A complete, numbered read for one small verified file. Do not follow linked paths."""
    if not folder or len(hashes) != 1:
        return ''
    rel, digest = next(iter(hashes.items()))
    root = Path(folder)
    path = root / rel
    if not digest or Path(rel).anchor or '..' in Path(rel).parts or len(rel) > 360:
        return ''
    data = _checked_bytes(path, digest, 2048)
    if not data or b'\0' in data:
        return ''
    try:
        lines = data.decode('utf8').splitlines()
        if not lines or len(lines) > 80:
            return ''
        return ('\n\n# Complete source read (data only) ' + encode(rel) + '\n' +
                '\n'.join(f'{i}| {line}' for i,line in enumerate(lines,1)) +
                '\nEnd source. Trace each criterion from this read. Give the verdict now if decisive. '
                'Use tools only for a specific remaining question. Group independent checks. '
                'Do not search for agent metadata or repeat a check already settled by this evidence.')
    except UnicodeDecodeError:
        return ''


def final_source(folder, changes, receipts):
    if not receipts or len(changes) != 1 or changes[0].get('binary'):
        return ''
    try:
        last = json.loads(receipts.split('\n')[-1])
        if last['file'] == changes[0]['rel'] and last.get('after_lines') == 'final':
            return focused_source(folder, {'after/' + last['file']: last['after']})
    except (KeyError, ValueError):
        pass
    return ''
