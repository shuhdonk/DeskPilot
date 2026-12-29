"""DeskPilot release interlock. Local coordination, not a sandbox for shell users."""
import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time
import sys
import uuid

TARGETS = {'build_linux': 'linux', 'build_installer': 'windows'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def manifest(root):
    """Relative names allow an exact copy elsewhere. Never import the staged builders."""
    root = Path(root)
    app, setup = root/'app', root/'installer'
    files = [app/'deskpilot.py', app/'web_main.py', app/'web_ui.html',
             setup/'build_linux.py', setup/'build_installer.py', setup/'verify_release.py']
    for folder in (app, setup):
        files.extend(p for p in folder.iterdir() if p.is_file() and
                     (p.suffix.lower() in {'.py','.html','.js','.css','.iss','.ico','.toml','.in','.sh','.cmd','.bat','.ps1','.spec','.cfg','.ini','.lock'}
                      or p.name in {'requirements.txt','package.json','package-lock.json','INSTALL_LINUX.md','OPTIONAL_EXTRAS.txt','KOKORO-LICENSE.txt','deskpilot.png'}))
    for folder in (app/'ui', app/'next', app/'fixtures', app/'tests', setup/'tests'):
        if folder.exists():
            files.extend(p for p in folder.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc')
    return {p.relative_to(root).as_posix(): sha(p.read_bytes()) for p in sorted(set(files))}


def revision(files):
    return sha(json.dumps(files, sort_keys=True).encode())


def targets(command):
    # Match the Python entry point, not other tools' positional file arguments.
    # Only unquoted separators start a command. Wrappers not recognized here
    # still reach the authoritative check inside the release entry point.
    parts = re.findall(r'''(?:"[^"]*"|'[^']*'|[^"'&|;\r\n])+''', command)
    for part in parts:
        args = [word.strip('"\'') for word in re.findall(r'''"[^"]*"|'[^']*'|\S+''', part)]
        if not args:
            continue
        exe = re.split(r'[/\\]',args.pop(0))[-1].lstrip('@')
        if not re.fullmatch(r'py(?:thon)?w?(?:[23][.\d]*)?(?:\.exe)?', exe, re.I):
            continue
        while args and args[0].startswith('-') and args[0] not in ('-m','--'):
            opt = args.pop(0)
            if opt.startswith('-c'):
                args.clear()
            elif opt in ('-X','-W','--check-hash-based-pycs') and args:
                args.pop(0)
        module = bool(args and args[0]=='-m')
        if module or args[:1]==['--']:
            args.pop(0)
        if not args or any(x in ('-h','--help','--dev') for x in args[1:]):
            continue
        args[0] = args[0].lower()
        name = args[0].split('.')[-1] if module else re.split(r'[/\\]',args[0])[-1].removesuffix('.py')
        if name in TARGETS:
            yield TARGETS[name]


def output_names(version):
    return {'windows': [f'DeskPilot-Setup-{version}.exe', f'DeskPilot-Setup-{version}.sha256'],
            'linux': [f'DeskPilot-{version}-linux.zip']}


class Blocked(RuntimeError):
    pass


class Gate:
    def __init__(self, root, profile):
        self.root = Path(root).resolve()
        self.profile = Path(profile).resolve()
        self.key = os.path.normcase(str(self.root))
        self.db = self.profile/('release-'+sha(self.key.encode())+'.sqlite')

    @contextmanager
    def state(self):
        self.profile.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db, timeout=10)
        try:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS gate (id INTEGER PRIMARY KEY, body TEXT)')
            row = db.execute('SELECT body FROM gate WHERE id=1').fetchone()
            s = json.loads(row[0]) if row else dict(project=self.key, reviews={}, tests={}, launches={}, paused=False)
            if s['project'] != self.key:
                raise Blocked('Wrong project')
            yield s
            db.execute('INSERT OR REPLACE INTO gate VALUES(1,?)', (json.dumps(s),))
            db.commit()
        finally:
            db.close()

    def observe(self):
        """Persist the first pre-edit digest even when the turn never finishes."""
        with self.state() as s:
            files = manifest(self.root)
            if not s.get('last'):
                s.setdefault('origin', revision(files))
        return files

    def start(self, token, reason='', baseline=None, supplemental=False):
        files = manifest(self.root)
        with self.state() as s:
            if token in s['reviews']:
                return
            previous = s['reviews'].get(s.get('last'), {})
            anchor = previous.get('rev') or s.get('origin')
            intervening = bool(anchor and baseline and anchor != revision(baseline))
            s['reviews'][token] = dict(rev=revision(files), status=reason or 'pending',
                                       intervening=intervening, files=files, baseline=baseline or {}, outcomes=[])
            if supplemental:
                return
            s['last'] = token
            s['requested'] = revision(files) if reason == 'manual review' else ''
            s.pop('blocked', None)

    def request(self, token):
        with self.state() as s:
            s['requested'] = s['reviews'][token]['rev']

    def limit(self, token, reason):
        with self.state() as s:
            s['reviews'][token]['limited'] = reason

    def gap(self, token, reason):
        with self.state() as s:
            r = s['reviews'].get(token)
            if r and r['status']=='pending':
                r['status'] = reason

    def bind(self, rec):
        """Bind the actual frozen delta, not just the contents at callback time."""
        with self.state() as s:
            r = s['reviews'][rec['tok']]
            if r['status'] != 'pending' or 'expected' in r:
                return
            files, before = r['files'], r.pop('baseline', {})
            changed = {k for k in set(files)|set(before) if files.get(k)!=before.get(k)}
            seen = set()
            for c in rec['changes']:
                rel = c['rel'].replace('\\','/')
                if rel not in changed:
                    continue
                p = Path(rec['dir'])/'after'/rel
                if (not c.get('binary') and ((c['status']=='deleted' and rel not in files) or
                        (p.is_file() and sha(p.read_bytes())==files.get(rel)))):
                    seen.add(rel)
            if rec.get('manual'):
                r['missing'] = ['supplemental review of saved edits']
            elif not changed or changed-seen or rec.get('note'):
                r['missing'] = sorted(changed-seen) or ['incomplete snapshot or no source delta']
            r['expected'] = [v['name'] for v in rec['revs']]
            r['report'] = str(Path(rec['dir'])/'review.md')
            r['selection_note'] = rec.get('rnote', '')
            r['requested_roles'] = rec.get('requested_roles', [])
            if not r['requested_roles'] and r['selection_note']:
                r['limited'] = 'reviewer selection not recorded'
            available = {rv.get('role') for rv in rec['revs'] if not rv.get('missing')}
            r['unavailable'] = sorted(set(r['requested_roles']) - available)

    def finish(self, token, outcomes, findings, stopped=False):
        with self.state() as s:
            r = s['reviews'].get(token)
            if not r or r['status']!='pending':
                return
            r.update(outcomes=outcomes, findings=findings)
            expected = r.get('expected', [])
            if stopped:
                s['stop_epoch'] = s.get('stop_epoch', 0) + 1
                s['paused'] = True
                status = 'interrupted'
            elif findings:
                status = 'open findings: '+str(findings)
            elif r.get('unavailable') or not expected or expected != [x[0] for x in outcomes] or any(x[1]=='failed' for x in outcomes):
                status = 'failed or unavailable reviewer'
            elif findings is None or r.get('intervening') or r.get('limited') or r.get('missing') or any(x[1]!='complete' for x in outcomes):
                status = 'partial coverage'
            else:
                status = 'clean'
            r['status'] = status
            r.pop('files', None)

    def pause(self, paused=True):
        with self.state() as s:
            if paused:
                s['stop_epoch'] = s.get('stop_epoch', 0) + 1
            s['paused'] = paused

    def test(self, argv, *, batch=None):
        if not argv:
            raise ValueError('Supply a test command')
        rev = revision(manifest(self.root))
        token = uuid.uuid4().hex
        with self.state() as s:
            if any(t['argv']==argv and t['status']=='pending' for t in s['tests'].values()):
                raise Blocked('Same test already pending')
            row = dict(rev=rev, argv=argv, status='pending')
            if batch is not None:
                # Hold one pending entry for the entire selection, including
                # the gaps between groups of parallel subprocesses.
                row['focused'] = batch.begin(s, rev)
            s['tests'][token] = row
        try:
            code = batch.run(self, token) if batch is not None else subprocess.call(argv, cwd=self.root)
        except OSError as exc:
            if batch is not None:
                print('Focused test execution failed:', exc, file=sys.stderr)
            code = 127
        with self.state() as s:
            t = s['tests'][token]
            if t['status'] != 'pending':
                return 1
            if batch is not None:
                t['focused'] = batch.report()
                if s['paused'] or batch.epoch != s.get('stop_epoch', 0):
                    code = 1
            t.update(exit=code,status='failed' if code or revision(manifest(self.root))!=rev else 'passed')
        return code or int(t['status'] != 'passed')

    @staticmethod
    def blockers(s, rev):
        reasons = []
        if s['paused']:
            reasons.append('Stopped: explicit resume required')
        tests = {}
        for t in s['tests'].values():
            tests[tuple(t['argv'])] = t
            if t['status']=='pending':
                reasons.append('pending test')
        if not any(t['rev']==rev and t['status']=='passed' for t in tests.values()):
            reasons.append('no passing test for revision')
        if any(t['status']=='failed' for t in tests.values()):
            reasons.append('failed test: rerun same command')
        if s.get('requested') != rev:
            reasons.append('pre-build review not requested for this revision')
        if s.get('reviews',{}).get(s.get('last'),{}).get('rev')!=rev:
            reasons.append('new or changed inputs: request source review')
        for tok,r in s['reviews'].items():
            if r['status'] not in ('clean','verified'):
                detail = ', '.join(name+': '+outcome for name,outcome in r['outcomes'] if outcome!='complete')
                reasons.append(tok+': '+r['status']+(' ('+detail+')' if detail else ''))
        return list(dict.fromkeys(reasons))

    def attest(self, path):
        evidence = json.loads(Path(path).read_text('utf8'))
        with self.state() as s:
            rev = revision(manifest(self.root))
            gaps = {k for k,r in s['reviews'].items() if r['status'] not in ('verified','clean')}
            if (not gaps or s['paused'] or any(t['status']=='pending' for t in s['tests'].values()) or any(r['status']=='pending' for r in s['reviews'].values())
                    or evidence.get('revision')!=rev or s['reviews'][s['last']]['rev']!=rev
                    or evidence.get('project')!=self.key or not str(evidence.get('verifier') or '').strip()
                    or evidence.get('material_gaps')!=[] or set(evidence.get('checks',{}))!=gaps):
                raise Blocked('Need current revision, independent verifier and every settled gap; no material gaps')
            for k in gaps:
                item = evidence['checks'][k]
                for field in ('scope','method','result','resolution'):
                    if not isinstance(item.get(field),str) or not item[field].strip():
                        raise Blocked('Missing evidence: '+field)
                if item['result'] != 'pass':
                    raise Blocked('Unresolved verification result')
                r = s['reviews'][k]
                r.update(original=r['status'], status='verified', evidence=evidence)

    def interrupt(self, token):
        with self.state() as s:
            t = s['tests'].get(token)
            if t and t['status']=='pending':
                t['status'] = 'failed'
            r = s['reviews'].get(token)
            if r and r['status']=='pending':
                r['status'] = 'interrupted (operator confirmed process exited)'

    def check_outputs(self, s, rev, version, building=None):
        """Never mix source revisions in one output set, even before checksumming."""
        out = self.root/'installer/output'
        if building and (out/f'DeskPilot-{version}-SHA256SUMS.txt').exists():
            raise Blocked('existing output: checksum set already exists')
        for target, names in output_names(version).items():
            job = s['launches'].get(rev+':'+target, {})
            if building and any(k.split(':')[0]!=rev and j['names']==names for k,j in s['launches'].items()):
                raise Blocked('Different revision already claimed this version')
            if building==target:
                if any((out/n).exists() for n in names):
                    raise Blocked('existing output: reconcile before launch')
                selected = names
            elif not building or job.get('state')=='promoted' or any((out/n).exists() for n in names):
                if job.get('state')!='promoted' or any(not (out/n).is_file() or
                        sha((out/n).read_bytes())!=job['hashes'].get(n) for n in names):
                    raise Blocked('Missing, foreign or stale '+target+' output')
        if building:
            return selected

    def verify_pair(self, version):
        with self.state() as s:
            self.check_outputs(s, revision(manifest(self.root)), version)

    def version(self):
        source = (self.root/'app/deskpilot.py').read_text('utf8')
        match = re.search(r'^VERSION\s*=\s*"([\d.]+)"', source, re.M)
        if not match:
            raise Blocked('Missing release version')
        return match[1]

    def check(self, target, stage=None, claim=False, expected=None, prepare=False):
        with self.state() as s:
            rev = revision(manifest(self.root))
            reasons = self.blockers(s, rev)
            ticket = (rev, s.get('stop_epoch', 0))
            if expected is not None and ticket[1] != expected[1]:
                reasons.append('Stopped during preflight; start a new explicit invocation')
            if expected is not None and rev != expected[0]:
                reasons.append('Revision changed during preflight')
            if stage and revision(manifest(stage))!=rev:
                reasons.append('staged inputs differ')
            if not reasons:
                try:
                    version = self.version()
                    names = self.check_outputs(s, rev, version, target)
                except Blocked as exc:
                    reasons.append(str(exc))
            key = rev+':'+target
            if key in s['launches']:
                reasons.append(target+' already claimed: '+s['launches'][key]['state'])
            if reasons:
                s['blocked'] = '; '.join(reasons)
            elif claim:
                s['launches'][key] = dict(state='claimed', stage=str(stage), names=names, version=version)
                s.pop('blocked',None)
        if reasons:
            raise Blocked('; '.join(reasons))
        return ticket if prepare else rev

    def status(self):
        with self.state() as s:
            rev = revision(manifest(self.root))
            return dict(s,revision=rev, blockers=self.blockers(s,rev))

    def poll_activity(self):
        """Called from the UI. One worker per cached project; never wait on I/O."""
        now = time.monotonic()
        if now >= getattr(self, '_refresh', 0) and not getattr(self, '_busy', False):
            self._busy = True
            def refresh():
                try:
                    self._summary = self.activity()
                except Exception:
                    self._summary = 'Release inputs unverified: status unavailable'
                finally:
                    self._refresh = time.monotonic() + 2
                    self._busy = False
            threading.Thread(target=refresh, daemon=True, name='release-status').start()
        return getattr(self, '_summary', 'Release: checking current inputs')

    def activity(self):
        if not self.db.exists():
            return 'Release: current inputs unverified'
        try:
            with closing(sqlite3.connect(self.db, timeout=.05)) as db:
                row = db.execute('SELECT body FROM gate WHERE id=1').fetchone()
        except sqlite3.Error:
            return 'Release status unavailable; recheck before packaging'
        if not row:
            return 'Release: current inputs unverified'
        s = json.loads(row[0])
        rev = revision(manifest(self.root))
        why = self.blockers(s, rev)
        focused = next((t for t in reversed(list(s['tests'].values()))
                        if t['rev'] == rev and 'focused' in t), None)
        if focused:
            f = focused['focused']
            why.append('Focused tests %s (%d selected, %d reused, %d unmatched)' %
                       (focused['status'], len(f['selected']), len(f['reused']), len(f['gaps'])))
        if s.get('blocked'):
            why.append('Last refusal: '+s['blocked'])
        try:
            version = self.version()
        except Blocked as exc:
            why.append(str(exc))
            version = None
        for key, job in s['launches'].items():
            other, target = key.split(':')
            if other == rev:
                why.append(target+': '+job['state'])
            elif version and job.get('version') == version:
                why.append(target+': '+job['state']+' on '+other[:10]+'; version conflict blocks both targets')
        if version:
            out = self.root/'installer/output'
            for target, names in output_names(version).items():
                if rev+':'+target not in s['launches'] and any((out/name).exists() for name in names):
                    why.append(target+': existing output; reconcile before launch')
            if (out/f'DeskPilot-{version}-SHA256SUMS.txt').exists():
                why.append('existing checksum set blocks both targets')
        return 'Release snapshot '+rev[:10]+': '+('; '.join(why) or 'source checks passed; rechecked at launch')


    def promote(self, target, rev, stage, artifacts):
        with self.state() as s:
            job = s['launches'][rev+':'+target]
            if ([p.name for p in artifacts]!=job['names'] or job['state']!='claimed' or job['stage']!=str(stage) or not artifacts or
                    self.blockers(s,rev) or revision(manifest(stage))!=rev):
                raise Blocked('Stale, interrupted or unverified build')
            original = manifest(self.root)
            if revision(original)!=rev:
                raise Blocked('Stale, interrupted or unverified build')
            self.check_outputs(s, rev, job['version'], target)
            dest = self.root/'installer/output'
            dest.mkdir(exist_ok=True)
            if any(not p.is_file() or not p.stat().st_size or (dest/p.name).exists() for p in artifacts):
                raise Blocked('Missing or existing output; reconcile manually')
            hashes = {p.name:sha(p.read_bytes()) for p in artifacts}
            linked = []
            try:
                for p in artifacts:
                    os.link(p, dest/p.name)
                    linked.append(p)
            except OSError:
                for p in linked:
                    if p.samefile(dest/p.name):
                        (dest/p.name).unlink()
                raise
            job.update(state='promoted', hashes=hashes)
            # Automatic reviews discard their transient file maps on finish.
            # Keep one verified baseline for the next test selection.
            s['focused_baseline'] = dict(rev=rev, files=original)
        for p in artifacts:
            p.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['status','manual','test','attest','resume','interrupt'])
    parser.add_argument('args',nargs=argparse.REMAINDER)
    args = parser.parse_args()
    gate = Gate(os.environ['DP_RELEASE_ROOT'],os.environ['DP_RELEASE_PROFILE'])
    if args.action=='manual':
        gate.start(uuid.uuid4().hex, 'manual review')
    if args.action=='test':
        return gate.test(args.args)
    if args.action=='attest':
        gate.attest(args.args[0])
    if args.action=='resume':
        gate.pause(False)
    if args.action=='interrupt':
        gate.interrupt(args.args[0])
    print(json.dumps(gate.status(),indent=2,default=str))


if __name__=='__main__':
    sys.exit(main())
