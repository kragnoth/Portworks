"""modkit mapdb: permanent old->new API mappings built from compiled jars (see build.py, Extract.java).

Rows (jsonl.gz, first line = header):
  {"kind":"class","old":"net/x/Foo","new":[{"to":"net/y/Foo","conf":0.9,"why":"..."}]}
  {"kind":"method"|"field","old":"Entity.hurt(DamageSource, float) -> boolean","key":"net/.../Entity.hurt:(...)Z",
   "evidence":30,"np":2,"new":[{"to":"...","key":"...","np":3,"conf":0.72,"why":"callsite 14/30","example":"Entity.baseTick"}]}
status: removed | private (still there, no longer accessible) | deprecated (newly) | callers_moved (still there, but
vanilla/NeoForge's own callers switched to the candidate) | inherited (now declared on a supertype: call sites
usually compile as is) | resignatured (same name and arity, parameter/return types changed). used = how many
vanilla/NeoForge methods referenced it in the old version (how "major" it is).
Unchanged members that are used anywhere are listed in <label>.same.tsv.gz (key<TAB>used), so "not changed" is a
positive answer, not a gap.
conf is 0..1: 'same name, new signature' ~0.8, call-site evidence scales with how many of vanilla/NeoForge's own
callers made the same switch, 'target deprecated' costs 0.25. An empty "new" means no replacement was found:
the API was removed or redesigned (read the example callers / the new sources).
"""
import glob, gzip, json, os
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))


def dotted(internal):
    return internal.replace('/', '.').replace('$', '.')


class MapDB:
    def __init__(self, paths=None):
        self.members = defaultdict(list)   # (owner dotted, name) -> rows
        self.by_name = defaultdict(list)   # name -> rows
        self.classes = {}                  # old fq dotted -> row
        self.labels = []
        self.same = {}                     # (owner dotted, name) -> [(desc, used)]
        for p in sorted(glob.glob(os.path.join(HERE, '*.same.tsv.gz'))) if paths is None else []:
            with gzip.open(p, 'rt', encoding='utf-8') as f:
                for line in f:
                    key, _, used = line.rstrip('\n').partition('\t')
                    head, _, desc = key.partition(':')
                    owner, _, name = head.rpartition('.')
                    self.same.setdefault((dotted(owner), name), []).append((desc, int(used)))
        for p in paths or sorted(glob.glob(os.path.join(HERE, '*.jsonl.gz'))):
            with gzip.open(p, 'rt', encoding='utf-8') as f:
                head = json.loads(f.readline())
                self.labels.append(head.get('mapdb', os.path.basename(p)))
                for line in f:
                    r = json.loads(line)
                    if r['kind'] == 'class':
                        self.classes[dotted(r['old'])] = r
                        continue
                    owner, _, rest = r['key'].partition(':')[0].rpartition('.')
                    name = r['key'].partition(':')[0].rpartition('.')[2]
                    self.members[(dotted(owner), name)].append(r)
                    self.by_name[name].append(r)
        self._overrides()

    def _overrides(self):
        """Curated mappings (overrides.json) go first: they replace the computed candidates for that key."""
        p = os.path.join(HERE, 'overrides.json')
        if not os.path.exists(p):
            return
        for k, cands in json.load(open(p, encoding='utf-8')).items():
            if k.startswith('_'):
                continue
            if k.startswith('class:'):
                old = k[6:]
                self.classes[dotted(old)] = {'kind': 'class', 'old': old, 'new': cands, 'curated': True}
                continue
            head = k.partition(':')[0]
            owner, _, name = head.rpartition('.')
            rows = [r for r in self.members.get((dotted(owner), name), []) if r['key'] == k]
            if rows:
                rows[0]['new'] = cands + [c for c in rows[0]['new'] if c.get('key') not in {x.get('key') for x in cands}]
                rows[0]['status'] = rows[0].get('status') if rows[0].get('status') not in (None, 'same') else 'removed'
            else:
                r = {'kind': 'method' if ':' in k else 'field', 'old': f"{owner.rsplit('/', 1)[-1]}.{name}", 'key': k,
                     'evidence': 0, 'status': 'removed', 'used': 0, 'new': cands}
                self.members[(dotted(owner), name)].append(r)
                self.by_name[name].append(r)
            self.same.pop((dotted(owner), name), None)

    def __bool__(self):
        return bool(self.members or self.classes)

    def lookup(self, owners, name, nargs=None):
        """Rows for `name` declared on any of `owners` (fq, dotted), filtered by arity when given."""
        out = []
        for o in owners:
            for r in self.members.get((o, name), []):
                if nargs is None or r.get('np') in (None, nargs):
                    out.append(r)
        return out

    def query(self, text):
        """CLI search: 'Entity.hurt', 'hurt', 'net.minecraft.world.entity.Entity.hurt', or a class name."""
        text = text.replace('#', '.').rstrip('()')
        if '.' in text:
            cls, _, name = text.rpartition('.')
            hits = [r for (o, n), rs in self.members.items() if n == name and (o == cls or o.endswith('.' + cls)) for r in rs]
            hits += [{'kind': 'same', 'old': f'{o}.{n}', 'desc': d, 'used': u}
                     for (o, n), ds in self.same.items() if n == name and (o == cls or o.endswith('.' + cls)) for d, u in ds]
            if hits:
                return hits
            hits = [r for o, r in self.classes.items() if o == text or o.endswith('.' + text)]
            if hits:
                return hits
            return [r for (o, n), rs in self.members.items() if o == text or o.endswith('.' + text) for r in rs]
        return self.by_name.get(text, []) + [r for o, r in self.classes.items() if o.endswith('.' + text)]


def fmt(r, top=3, min_conf=0.0):
    if r['kind'] == 'same':
        from .build import jdesc
        cls, _, name = r['old'].rpartition('.')
        sig = ''
        if r['desc'].startswith('('):
            ps, ret = jdesc(r['desc']); sig = f"({', '.join(ps)}) -> {ret}"
        return f"{cls.rsplit('.', 1)[-1]}.{name}{sig}   unchanged (used by {r['used']} vanilla/NeoForge callers)"
    if r['kind'] == 'class':
        c = r['new']
        return f"CLASS {r['old']} -> " + (' | '.join(f"{x['to']} [{x['conf']:.2f} {x['why']}]" for x in c) or '(removed)')
    cands = [x for x in r['new'] if x['conf'] >= min_conf][:top]
    lines = [f"{r['old']}   [{r.get('status', 'removed')}; used by {r.get('used', 0)}; evidence {r['evidence']}]"]
    for x in cands:
        ex = f" e.g. {x['example']}" if x.get('example') else ''
        lines.append(f"    {x['conf']:.2f}  {x['to']}   [{x['why']}{ex}]")
    if not cands:
        lines.append('    (no replacement found: removed or redesigned)')
    return '\n'.join(lines)
