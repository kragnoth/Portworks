#!/usr/bin/env python3
"""stagekit: idempotent apply scripts for staged hand-off jobs (docs/handoff/STAGED.md).

A stage's apply.py imports this module and describes its changes as operations. Every operation checks before it
writes, so an apply script can run on any main that already has other stages merged, and running it twice changes
nothing. Nothing is ever overwritten silently: a file that exists with different content, or an anchor that can't be
found, is reported as CONFLICT / FAIL and the script exits 1 with the project left as it was for that operation.

    import sys, os; sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'tools'))
    from stagekit import Stage
    s = Stage(__file__)                       # stage id = folder name; repo root found from the stage folder
    s.copy_tree('port')                       # port/ mirrors the repo root (src/main/java/..., src/main/resources/...)
    J = 'src/main/java/com/simibubi/create/'
    s.add_import(J + 'CreateClient.java', 'com.simibubi.create.AllMovementRenders')
    s.insert_after(J + 'CreateClient.java', 'AllPartialModels.init();', 'AllMovementRenders.registerDefaults();')
    s.replace(J + 'Foo.java', 'return null; // port: actors', 'return actors;')
    s.merge_json('src/main/resources/assets/create/lang/en_us.json', {'create.some.key': 'Text'})
    s.done()

Run:  python3 handoff/<id>/apply.py [--check] [--root DIR]
  --check  report what would change, write nothing (exit 1 if anything would FAIL / CONFLICT)
  --root   apply to another checkout (default: the repo that contains the stage folder)

Self-test: python3 tools/stagekit.py selftest
"""
import argparse
import json
import os
import re
import shutil
import sys


def _norm(s):
    return re.sub(r'\s+', ' ', s).strip()


class Stage:
    def __init__(self, script_file, argv=None):
        ap = argparse.ArgumentParser(description='apply a staged hand-off job')
        ap.add_argument('--check', action='store_true', help='dry run: report only')
        ap.add_argument('--root', help='repo root to apply to (default: the one holding this stage)')
        a = ap.parse_args(sys.argv[1:] if argv is None else argv)
        self.dir = os.path.dirname(os.path.abspath(script_file))
        self.id = os.path.basename(self.dir)
        self.root = os.path.abspath(a.root) if a.root else os.path.abspath(os.path.join(self.dir, '..', '..'))
        self.check = a.check
        self.counts = {'ADD': 0, 'EDIT': 0, 'SKIP': 0, 'CONFLICT': 0, 'FAIL': 0}
        self._deleted = set()  # paths delete() removed (or would remove, in --check)
        print(f'# stage {self.id} -> {self.root}' + (' (check only)' if self.check else ''))

    # ---- helpers
    def _p(self, rel):
        return os.path.join(self.root, rel)

    def _log(self, kind, rel, msg=''):
        self.counts[kind] += 1
        if kind != 'SKIP' or os.environ.get('STAGEKIT_VERBOSE'):
            print(f'{kind:8} {rel}' + (f'  {msg}' if msg else ''))

    def _read(self, rel):
        p = self._p(rel)
        if not os.path.exists(p):
            return None
        return open(p, encoding='utf-8').read()

    def _write(self, rel, text):
        if self.check:
            return
        p = self._p(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'w', encoding='utf-8').write(text)

    def _find(self, text, anchor):
        """anchor: literal text, or 're:<pattern>' (multiline). Must match exactly once. Returns (start, end) or a
        message."""
        if anchor.startswith('re:'):
            ms = list(re.finditer(anchor[3:], text, re.M))
        else:
            ms = [m for m in re.finditer(re.escape(anchor), text)]
        if len(ms) != 1:
            return f'anchor found {len(ms)}x (need exactly 1): {anchor[:70]!r}'
        return ms[0].start(), ms[0].end()

    # ---- files
    def copy_tree(self, sub='port', owns=()):
        """Copy every file under <stage>/<sub>/ to the same path under the repo root.
        New file -> ADD. Identical -> SKIP. Different -> CONFLICT (project file kept), unless its repo-relative path is
        in `owns` (files this stage replaces wholesale; use sparingly, only for files no other stage edits)."""
        base = os.path.join(self.dir, sub)
        if not os.path.isdir(base):
            self._log('SKIP', sub, 'no files yet'); return
        for dp, _, fs in os.walk(base):
            for f in sorted(fs):
                if f in ('.keep', '.gitkeep'): continue
                sp = os.path.join(dp, f)
                rel = os.path.relpath(sp, base).replace(os.sep, '/')
                if rel.endswith('lang/en_us.json'):
                    self.merge_json(rel, json.load(open(sp, encoding='utf-8'))); continue
                if '/tags/' in rel and rel.endswith('.json'):
                    self.add_tag(rel, json.load(open(sp, encoding='utf-8')).get('values', [])); continue
                tp = self._p(rel)
                if os.path.exists(tp) and rel not in self._deleted:
                    if open(sp, 'rb').read() == open(tp, 'rb').read():
                        self._log('SKIP', rel, 'identical')
                    elif rel in owns:
                        if not self.check: shutil.copy(sp, tp)
                        self._log('EDIT', rel, 'replaced (owned by this stage)')
                    else:
                        self._log('CONFLICT', rel, 'exists with different content; edit it with insert/replace ops')
                    continue
                if not self.check:
                    os.makedirs(os.path.dirname(tp), exist_ok=True); shutil.copy(sp, tp)
                self._log('ADD', rel)

    def delete(self, rel, expect_contains=None):
        """Delete a file (e.g. a placeholder this stage supersedes). Only if it still contains `expect_contains`."""
        t = self._read(rel)
        if t is None:
            self._log('SKIP', rel, 'already gone'); return
        if expect_contains and expect_contains not in t:
            self._log('CONFLICT', rel, f'not deleted: no longer contains {expect_contains!r}'); return
        if not self.check: os.remove(self._p(rel))
        self._deleted.add(rel)
        self._log('EDIT', rel, 'deleted')

    # ---- text edits (all idempotent: skipped when the new text is already present)
    def insert_after(self, rel, anchor, text, newline=True):
        self._insert(rel, anchor, text, after=True, newline=newline)

    def insert_before(self, rel, anchor, text, newline=True):
        self._insert(rel, anchor, text, after=False, newline=newline)

    def _insert(self, rel, anchor, text, after, newline):
        t = self._read(rel)
        if t is None:
            self._log('FAIL', rel, 'file missing'); return
        if _norm(text) in _norm(t):
            self._log('SKIP', rel, 'already has: ' + _norm(text)[:50]); return
        r = self._find(t, anchor)
        if isinstance(r, str):
            self._log('FAIL', rel, r); return
        if after:
            # insert after the end of the anchor's line
            eol = t.find('\n', r[1]); eol = len(t) if eol < 0 else eol + 1
            ins = text + ('\n' if newline and not text.endswith('\n') else '')
            t = t[:eol] + ins + t[eol:]
        else:
            bol = t.rfind('\n', 0, r[0]) + 1
            ins = text + ('\n' if newline and not text.endswith('\n') else '')
            t = t[:bol] + ins + t[bol:]
        self._write(rel, t)
        self._log('EDIT', rel, ('after ' if after else 'before ') + repr(anchor[:40]))

    def replace(self, rel, old, new):
        """Replace exactly one occurrence of `old` with `new`. SKIP if `new` is already present (so `new` must be
        distinctive: include enough surrounding text that it can't already exist for another reason)."""
        t = self._read(rel)
        if t is None:
            self._log('FAIL', rel, 'file missing'); return
        if new in t:
            self._log('SKIP', rel, 'already replaced'); return
        n_old = t.count(old)
        if n_old != 1:
            self._log('FAIL', rel, f'replace: old text found {n_old}x (need exactly 1): {old[:60]!r}'); return
        self._write(rel, t.replace(old, new, 1))
        self._log('EDIT', rel, 'replace ' + repr(_norm(old)[:40]))

    def add_import(self, rel, fqn, static=False):
        t = self._read(rel)
        if t is None:
            self._log('FAIL', rel, 'file missing'); return
        line = f'import {"static " if static else ""}{fqn};'
        if re.search(r'^' + re.escape(line) + r'\s*$', t, re.M):
            self._log('SKIP', rel, 'import present'); return
        ims = list(re.finditer(r'^import .*;\s*$', t, re.M))
        if ims:
            pos = ims[-1].end()
            t = t[:pos] + '\n' + line + t[pos:]
        else:
            m = re.search(r'^package .*;\s*$', t, re.M)
            if not m:
                self._log('FAIL', rel, 'no package line'); return
            t = t[:m.end()] + '\n\n' + line + t[m.end():]
        self._write(rel, t)
        self._log('EDIT', rel, line)

    # ---- json
    def merge_json(self, rel, data):
        """Add keys that are missing (recursively). Existing keys are never changed; a different existing value is
        reported as CONFLICT for that key (the rest still merges)."""
        cur_t = self._read(rel)
        cur = json.loads(cur_t) if cur_t else {}
        added, clash = [], []

        def merge(dst, src, path):
            for k, v in src.items():
                if k not in dst:
                    dst[k] = v; added.append(path + k)
                elif isinstance(dst[k], dict) and isinstance(v, dict):
                    merge(dst[k], v, path + k + '.')
                elif dst[k] != v:
                    clash.append(path + k)
        merge(cur, data, '')
        for c in clash:
            self._log('CONFLICT', rel, f'key {c!r} exists with another value (kept)')
        if not added:
            if not clash: self._log('SKIP', rel, 'all keys present')
            return
        self._write(rel, json.dumps(cur, indent=2, ensure_ascii=False) + '\n')
        self._log('ADD' if cur_t is None else 'EDIT', rel, f'+{len(added)} key(s)')

    def add_tag(self, rel, values):
        """Union `values` into a tag file's "values" list (creates the file if missing)."""
        cur_t = self._read(rel)
        cur = json.loads(cur_t) if cur_t else {'values': []}
        vals = cur.setdefault('values', [])
        new = [v for v in values if v not in vals]
        if not new:
            self._log('SKIP', rel, 'tag values present'); return
        vals.extend(new)
        self._write(rel, json.dumps(cur, indent=2) + '\n')
        self._log('ADD' if cur_t is None else 'EDIT', rel, f'+{len(new)} value(s)')

    # ---- end
    def done(self):
        c = self.counts
        print(f'# {self.id}: {c["ADD"]} added, {c["EDIT"]} edited, {c["SKIP"]} already there, '
              f'{c["CONFLICT"]} conflict(s), {c["FAIL"]} failure(s)')
        bad = c['CONFLICT'] + c['FAIL']
        if bad:
            print('# NOT clean: fix the lines above (the project keeps its own version where it conflicted)')
        sys.exit(1 if bad else 0)


def _selftest():
    import tempfile
    root = tempfile.mkdtemp()
    st = os.path.join(root, 'handoff', 'T1'); os.makedirs(os.path.join(st, 'port', 'src', 'a'))
    os.makedirs(os.path.join(st, 'port', 'src', 'main', 'resources', 'assets', 'create', 'lang'))
    os.makedirs(os.path.join(st, 'port', 'src', 'main', 'resources', 'data', 'create', 'tags', 'block'))
    open(os.path.join(st, 'port', 'src', 'a', 'New.java'), 'w').write('class New {}\n')
    open(os.path.join(st, 'port', 'src', 'main', 'resources', 'assets', 'create', 'lang', 'en_us.json'), 'w').write(
        '{"k.new": "N"}')
    open(os.path.join(st, 'port', 'src', 'main', 'resources', 'data', 'create', 'tags', 'block', 't.json'), 'w').write(
        '{"values": ["minecraft:chest"]}')
    os.makedirs(os.path.join(root, 'src', 'a'))
    J = 'src/a/Reg.java'
    open(os.path.join(root, J), 'w').write('package a;\n\nimport x.Y;\n\nclass Reg {\n\tvoid init() {\n\t\tone();\n\t}\n}\n')
    os.makedirs(os.path.join(root, 'src', 'main', 'resources', 'assets', 'create', 'lang'))
    open(os.path.join(root, 'src', 'main', 'resources', 'assets', 'create', 'lang', 'en_us.json'), 'w').write('{"k.old": "O"}')
    script = os.path.join(st, 'apply.py')

    def run(check=False):
        s = Stage(script, ['--check'] if check else [])
        s.copy_tree('port')
        s.add_import(J, 'x.Z')
        s.insert_after(J, '\t\tone();', '\t\ttwo();')
        s.replace(J, 'void init()', 'public void init()')
        return s
    for i in range(2):  # second run must be all SKIP
        s = run()
        assert s.counts['FAIL'] == s.counts['CONFLICT'] == 0, s.counts
        if i == 1: assert s.counts['ADD'] == s.counts['EDIT'] == 0, s.counts
    t = open(os.path.join(root, J)).read()
    assert t.count('two();') == 1 and 'import x.Z;' in t and 'public void init()' in t, t
    lang = json.load(open(os.path.join(root, 'src/main/resources/assets/create/lang/en_us.json')))
    assert lang == {'k.old': 'O', 'k.new': 'N'}, lang
    s = Stage(script, [])
    s.insert_after(J, 'nothing_here()', 'x();')
    assert s.counts['FAIL'] == 1
    shutil.rmtree(root)
    print('stagekit selftest PASS')


if __name__ == '__main__':
    if sys.argv[1:] == ['selftest']:
        _selftest()
    else:
        print(__doc__)
