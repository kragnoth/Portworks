#!/usr/bin/env python3
"""modkit convert: rewrite old-version Java against the mapdb, by confidence, into a temp tree for an LLM to finish.

    python3 convert.py REFS.jsonl SRC_ROOT OUT_ROOT [--min 0.85] [--report OUT_ROOT/PORT_REPORT.md]

REFS.jsonl comes from Resolve.java (exact javac-resolved references). For every reference whose member changed, the
top mapdb candidate becomes an edit:
  rename            same arity, other name (getHolder -> get, moveTo -> snapTo)
  class rename      types, qualified names and imports (ResourceLocation -> Identifier)
  field -> accessor inv.items -> inv.getNonEquipmentItems()   (not when assigned to)
  moved static      Foo.bar(..) -> Baz.bar(..) (+ import)
  added parameter   filled from a variable in scope of that type, or (ServerLevel) <level-ish var>; else flagged
  dropped parameter argument removed
  override rename   a source method overriding a renamed/resignatured API method
Edits at or above --min are applied; everything else (and every edit the tool can't do safely) becomes a
`// PORT? conf old -> new [why]` comment at the end of the line, so the LLM pass only reads flagged lines.
"""
import json, os, re, shutil, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mapdb  # noqa: E402
from mapdb.build import jdesc  # noqa: E402


def simple(internal):
    return internal.rsplit('/', 1)[-1].replace('$', '.')


def dotted(internal):
    return internal.replace('/', '.').replace('$', '.')


def params(desc):
    ps = []
    i = 1
    while desc[i] != ')':
        j = i
        while desc[j] == '[':
            j += 1
        if desc[j] == 'L':
            j = desc.index(';', j)
        ps.append(desc[i:j + 1])
        i = j + 1
    return ps, desc[i + 1:]


def tname(d):
    """descriptor element -> internal class name (or primitive letter)"""
    return d[1:-1] if d.startswith('L') else d


class Converter:
    def __init__(self, min_conf=0.75, review_below=0.9):
        self.review = review_below
        self.templates = {k: v for k, v in json.load(open(os.path.join(HERE, 'templates.json'))).items() if not k.startswith('_')}
        self.notes = []
        sys.path.insert(0, HERE)
        self.db = mapdb.MapDB()
        self.min = min_conf
        self.rows = {}
        for (o, n), rs in self.db.members.items():
            for r in rs:
                self.rows[r['key']] = r
        self.cls = {}
        for o, r in self.db.classes.items():
            if r['new']:
                self.cls[r['old']] = r['new'][0]
        self.removed_cls = {r['old'] for r in self.db.classes.values() if not r['new']}
        self.hier = {}
        import glob, gzip
        for hp in glob.glob(os.path.join(os.path.dirname(HERE), 'mapdb', '*.hier.tsv.gz')):
            for line in gzip.open(hp, 'rt', encoding='utf-8'):
                c, sup, ifs = line.rstrip('\n').split('\t')
                self.hier[c] = [sup] + [i for i in ifs.split(',') if i]

    def ancestors(self, c):
        seen, todo = set(), [c]
        while todo:
            x = todo.pop()
            if x in seen or not x:
                continue
            seen.add(x)
            todo += self.hier.get(x, [])
        return seen

    def map_class(self, internal):
        c = self.cls.get(internal)
        return (c['to'], c['conf']) if c else (internal, 1.0)

    def same_type(self, old_d, new_d):
        if old_d == new_d:
            return True
        if old_d.startswith('L') and new_d.startswith('L'):
            return self.map_class(tname(old_d))[0] == tname(new_d)
        return False

    # ------------------------------------------------------------------ per file
    def convert_file(self, path, refs, out_path):
        src = open(path, encoding='utf-8').read()
        b = src.encode('utf-8')
        # javac positions are char offsets; work on the str (BMP assumption is fine for source code)
        edits, flags, imports_needed = [], defaultdict(list), set()
        stats = defaultdict(int)

        def line_of(pos):
            return src.count('\n', 0, pos)

        def flag(pos, conf, text):
            flags[line_of(pos)].append((conf, text))
            stats['flagged'] += 1

        def edit(s, e, text, conf, what):
            if s < 0 or e < s:
                return  # javac had no position for this tree
            edits.append((s, e, text, conf, what))
            stats[what] += 1

        imported = {}
        for r in refs:
            if r['t'] == 'imp' and not r.get('static'):
                imported[r['o']] = r

        for r in refs:
            t = r['t']
            if t == 'imp':
                self.do_import(r, src, edit, flag)
            elif t == 'type':
                if r['s'] < 0:
                    continue
                if r.get('q'):
                    full = r['o'].replace('/', '.').replace('$', '.')
                    if not src.startswith(full, r['s']):
                        continue
                    r = dict(r, e=r['s'] + len(full))  # javac's end position is missing for some qualified names
                else:
                    m = re.compile(r'[\w$]+').match(src, r['s'])
                    if not m or m.group(0) != r['o'].rsplit('/', 1)[-1].rsplit('$', 1)[-1]:
                        continue  # synthetic type tree (implicit lambda parameter, var): nothing written in the source
                    r = dict(r, e=m.end())
                to, conf = self.map_class(r['o'])
                if to != r['o']:
                    if conf >= self.min:
                        new = dotted(to) if r.get('q') else simple(to)
                        old_txt = src[r['s']:r['e']]
                        if not r.get('q') and '.' in old_txt:
                            continue
                        if new != old_txt:
                            edit(r['s'], r['e'], new, conf, 'class')
                    else:
                        flag(r['s'], conf, f"{simple(r['o'])} -> {dotted(to)} [class]")
                elif r['o'] in self.removed_cls:
                    flag(r['s'], 0.0, f"class {simple(r['o'])} removed")
            elif t == 'ref':
                self.do_ref(r, src, edit, flag, imports_needed)
            elif t == 'ovr':
                self.do_override(r, src, edit, flag)

        out = self.apply(src, edits, flags, imports_needed, imported)
        import structural
        out, notes = structural.apply_all(out)
        for n_ in notes:
            stats['flagged'] += 1
            self.notes.append((path, n_))
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        open(out_path, 'w', encoding='utf-8').write(out)
        return stats, edits, flags

    def do_import(self, r, src, edit, flag):
        if r.get('static'):
            return
        to, conf = self.map_class(r['o'])
        if to != r['o']:
            if conf >= self.min:
                edit(r['s'], r['e'], dotted(to) if '$' not in to else to.replace('/', '.').replace('$', '.'), conf, 'import')
            else:
                flag(r['s'], conf, f"import {dotted(r['o'])} -> {dotted(to)}?")
        elif r['o'] in self.removed_cls:
            flag(r['s'], 0.0, f"import {dotted(r['o'])}: class removed")

    def candidate(self, key):
        row = self.rows.get(key)
        if not row or not row['new']:
            return row, None
        return row, row['new'][0]

    def do_ref(self, r, src, edit, flag, imports_needed):
        k, o, n, d = r['k'], r['o'], r['n'], r['d']
        key = f'{o}.{n}' + (f':{d}' if k != 'f' else '')
        t = self.templates.get(key)
        if t and r.get('cs', -1) >= 0 and r.get('ce', -1) > r['cs'] and (r.get('rs', -1) >= 0 or '{recv}' not in t['tpl']):
            recv = src[r['rs']:r['re']] if r.get('rs', -1) >= 0 else ''
            args = [src[a_[0]:a_[1]] for a_ in r.get('a', [])]
            try:
                text = t['tpl'].format(*args, recv=recv)
            except (IndexError, KeyError):
                text = None
            if text and t['conf'] >= self.min:
                edit(r['cs'], r['ce'], text, t['conf'], 'template')
                return
        row, x = self.candidate(key)
        if not row:
            return
        status = row.get('status', 'removed')
        if status == 'inherited':
            return
        if status in ('callers_moved', 'deprecated'):
            # still compiles: never rewrite working code, just point at what vanilla uses now
            if x:
                flag(r['s'], x['conf'], f"{row['old']} still works ({status}); vanilla uses {x['to']} [{x['why']}]")
            return
        if x is None:
            flag(r['s'], 0.0, f"{row['old']}: {status}, no replacement found")
            return
        conf = x['conf']
        ckey = x['key']
        co_n, _, cd = ckey.partition(':')
        co, _, cn = co_n.rpartition('.')
        to_pretty = x['to']
        why = f"{x['why']}"

        def low(extra=''):
            flag(r['s'], conf, f"{row['old']} -> {to_pretty} [{why}{extra}]")

        if k == 'c':
            low('; constructor')
            return
        # field
        if k == 'f':
            if not cd:  # field -> field
                if cn == n and self.map_class(o)[0] == co:
                    return
                if conf < self.min:
                    return low()
                if cn != n:
                    edit(r['s'], r['e'], cn, conf, 'field')
                if r.get('st') and co != self.map_class(o)[0]:
                    self.requalify(r, co, src, edit, flag, imports_needed, conf)
                return
            ps, _ = params(cd)
            if ps or r.get('lv'):
                return low('; field became a method' + ('; assigned to' if r.get('lv') else ''))
            if conf < self.min:
                return low()
            edit(r['s'], r['e'], f'{cn}()', conf, 'accessor')
            if r.get('st') and co != self.map_class(o)[0]:
                self.requalify(r, co, src, edit, flag, imports_needed, conf)
            return
        # method
        if not cd.startswith('('):
            return low('; method became a field')
        old_ps, old_ret = params(d)
        new_ps, new_ret = params(cd)
        same_owner = co == self.map_class(o)[0]
        if cn == n and len(old_ps) == len(new_ps) and same_owner:
            if not self.same_type(old_ret, new_ret):
                flag(r['s'], conf, f"{row['old']}: now returns {jdesc(new_ret)[1]} [{why}]")
            return
        if conf < self.min:
            return low()
        # instance method moved to an unrelated class: receiver would have to change
        if not r.get('st') and not same_owner:
            chain = [self.map_class(c)[0] for c in r.get('rt', [])] + [self.map_class(o)[0]]
            if co not in chain and not self.related(co, chain):
                return low('; other class')
        # parameters
        plan = self.align(old_ps, new_ps)
        if plan is None:
            return low('; parameters changed')
        arg_edits = []
        for op, idx, typ in plan:
            if op == 'ins':
                val, vconf = self.fill(typ, r)
                if val is None:
                    return low(f'; needs a {simple(tname(typ))}')
                pos = r['a'][idx][0] if idx < len(r.get('a', [])) else self.args_end(r, src)
                sep = ', ' if r.get('a') else ''
                text = (val + sep) if idx < len(r.get('a', [])) else ((', ' if r.get('a') else '') + val)
                arg_edits.append((pos, pos, text))
                conf = round(conf * vconf, 2)
                if val.startswith('(ServerLevel)'):
                    imports_needed.add('net.minecraft.server.level.ServerLevel')
            elif op == 'del':
                a = r['a'][idx]
                s, e = a
                if idx + 1 < len(r['a']):
                    e = r['a'][idx + 1][0]
                elif idx > 0:
                    s = r['a'][idx - 1][1]
                arg_edits.append((s, e, ''))
        if conf < self.min:
            return low()
        if cn != n:
            edit(r['s'], r['e'], cn, conf, 'rename')
        for s, e, text in arg_edits:
            edit(s, e, text, conf, 'args')
        if r.get('st') and not same_owner:
            self.requalify(r, co, src, edit, flag, imports_needed, conf)
        if not self.same_type(old_ret, new_ret):
            flag(r['s'], conf, f"{row['old']}: now returns {jdesc(new_ret)[1]}")

    def related(self, co, chain):
        # the candidate is declared on a supertype of the receiver in the NEW hierarchy (Registry -> HolderGetter)
        return any(co in self.ancestors(c) for c in chain) or any(simple(c) == simple(co) for c in chain)

    def requalify(self, r, co, src, edit, flag, imports_needed, conf):
        rs, re_ = r.get('rs', -1), r.get('re', -1)
        if rs is None or rs < 0:
            flag(r['s'], conf, f"static member now on {simple(co)}")
            return
        recv = src[rs:re_]
        if re.fullmatch(r'[A-Z][\w.]*', recv):
            edit(rs, re_, simple(co), conf, 'requalify')
            imports_needed.add(dotted(co))
        else:
            flag(r['s'], conf, f"static member now on {simple(co)}")

    def align(self, old_ps, new_ps):
        """Plan of ('ins', index, type) / ('del', index, None) turning old params into new; None if unclear."""
        if len(old_ps) == len(new_ps):
            return []
        if abs(len(old_ps) - len(new_ps)) > 2:
            return None
        i = j = 0
        plan = []
        while i < len(old_ps) or j < len(new_ps):
            if i < len(old_ps) and j < len(new_ps) and self.same_type(old_ps[i], new_ps[j]):
                i += 1; j += 1
            elif len(new_ps) - j > len(old_ps) - i:
                plan.append(('ins', i, new_ps[j])); j += 1
            elif len(old_ps) - i > len(new_ps) - j:
                plan.append(('del', i, None)); i += 1
            else:
                return None
        return plan

    def fill(self, typ, r):
        """A variable in scope for an inserted parameter of type `typ`: (text, confidence factor)."""
        want = tname(typ)
        locs = r.get('loc') or []
        for name, chain in locs:
            mapped = [self.map_class(c)[0] for c in chain]
            if mapped and mapped[0] == want:
                return name.replace('static ', ''), 1.0
        for name, chain in locs:
            mapped = [self.map_class(c)[0] for c in chain]
            if want in mapped:
                return name.replace('static ', ''), 0.95
        if want == 'net/minecraft/server/level/ServerLevel':
            for name, chain in locs:
                if 'net/minecraft/world/level/Level' in chain:
                    return f'(ServerLevel) {name.replace("static ", "")}', 0.9
            rt = r.get('rt') or []
            if 'net/minecraft/world/entity/Entity' in rt and r.get('rs', -1) >= 0:
                return None, 0  # receiver expression is reused below by the caller if needed
        return None, 0

    def args_end(self, r, src):
        ce = r.get('ce', -1)
        p = ce - 1
        while p > 0 and src[p] != ')':
            p -= 1
        return p

    def do_override(self, r, src, edit, flag):
        key = f"{r['o']}.{r['n']}:{r['d']}"
        row, x = self.candidate(key)
        if not row or r['s'] < 0:
            return
        if row.get('status') == 'inherited':
            return
        if x is None:
            flag(r['s'], 0.0, f"override {row['old']}: {row.get('status')}, no replacement found")
            return
        co_n, _, cd = x['key'].partition(':')
        cn = co_n.rpartition('.')[2]
        if not cd.startswith('('):
            return flag(r['s'], x['conf'], f"override {row['old']} -> {x['to']}")
        old_ps, _ = params(r['d'])
        new_ps, _ = params(cd)
        if len(old_ps) == len(new_ps) and all(self.same_type(a, b) for a, b in zip(old_ps, new_ps)) and x['conf'] >= self.min:
            if cn != r['n']:
                edit(r['s'], r['e'], cn, x['conf'], 'override')
            return
        flag(r['s'], x['conf'], f"override {row['old']} -> {x['to']} [{x['why']}]")

    # ------------------------------------------------------------------ apply
    def apply(self, src, edits, flags, imports_needed, imported):
        # drop overlapping edits (keep the higher confidence)
        edits.sort(key=lambda e: (e[0], -e[3]))
        kept, last_end = [], -1
        for e in edits:
            if e[0] < last_end and not (e[0] == e[1]):
                continue
            kept.append(e)
            last_end = max(last_end, e[1])
        out = src
        for s, e, text, conf, what in kept:
            if conf < self.review and what not in ('import',):
                flags[src.count('\n', 0, s)].append((conf, f'applied {what}: {src[s:e] or "+"} -> {text or "(removed)"} (check)'))
        for s, e, text, conf, what in sorted(kept, key=lambda e: (-e[0], -e[1])):
            out = out[:s] + text + out[e:]
        # flags: map old line numbers to new by counting newlines (edits never add/remove newlines)
        lines = out.split('\n')
        for ln, fl in flags.items():
            if ln < len(lines):
                todo = [(c, t) for c, t in fl if not t.startswith('applied ')]
                done = [(c, t) for c, t in fl if t.startswith('applied ')]
                if todo:
                    lines[ln] += '  // PORT? ' + ' | '.join(f'{c:.2f} {t}' for c, t in sorted(todo, key=lambda x: -x[0]))
                if done:
                    lines[ln] += '  // PORT~ ' + ' | '.join(f'{c:.2f} {t}' for c, t in done)
        out = '\n'.join(lines)
        # imports
        have = set(re.findall(r'^import\s+([\w.]+);', out, re.M))
        add = sorted(i for i in imports_needed if i not in have)
        if add:
            m = list(re.finditer(r'^import [^\n]+;\n', out, re.M))
            at = m[-1].end() if m else (re.search(r'^package [^\n]+;\n', out, re.M).end())
            out = out[:at] + ''.join(f'import {i};\n' for i in add) + out[at:]
        return out


def main():
    a = sys.argv
    refs_path, src_root, out_root = a[1], os.path.abspath(a[2]), os.path.abspath(a[3])
    min_conf = float(a[a.index('--min') + 1]) if '--min' in a else 0.75
    conv = Converter(min_conf)
    by_file = defaultdict(list)
    for line in open(refs_path, encoding='utf-8'):
        r = json.loads(line)
        by_file[os.path.abspath(r['f'])].append(r)
    total = defaultdict(int)
    report, applied = [], []
    for dirpath, _, files in os.walk(src_root):
        for fn in files:
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, src_root)
            dst = os.path.join(out_root, rel)
            if not fn.endswith('.java'):
                os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copy2(p, dst); continue
            stats, edits, flags = conv.convert_file(p, by_file.get(p, []), dst)
            osrc = open(p, encoding='utf-8').read()
            for s_, e_, text, c, what in edits:
                if what not in ('class', 'import'):
                    applied.append((c, f'{rel}:{osrc.count(chr(10), 0, s_) + 1}', f'{what}: {osrc[s_:e_] or "+"} -> {text or "(removed)"}'))
            for k, v in stats.items():
                total[k] += v
            if flags:
                src = open(dst, encoding='utf-8').read().split('\n')
                for ln in sorted(flags):
                    for c, t in sorted(flags[ln], key=lambda x: -x[0]):
                        report.append((c, f'{rel}:{ln + 1}', t))
    rp = a[a.index('--report') + 1] if '--report' in a else os.path.join(out_root, 'PORT_REPORT.md')
    with open(rp, 'w', encoding='utf-8') as f:
        f.write(f'# modkit convert report (min {min_conf})\n\napplied: ' + ', '.join(f'{k} {v}' for k, v in sorted(total.items()) if k != 'flagged')
                + f'\nflagged lines to finish: {total["flagged"]} (grep "// PORT?")\n\n')
        for c, where, t in sorted(report, key=lambda x: -x[0]):
            f.write(f'- {c:.2f} {where} {t}\n')
        if conv.notes:
            f.write('\n## Structural (read the class)\n\n')
            for pth, n_ in conv.notes:
                f.write(f'- {os.path.relpath(pth, src_root)}: {n_}\n')
        f.write('\n## Applied member edits (class renames and imports not listed)\n\n')
        for c, where, t in sorted(applied, key=lambda x: x[0]):
            f.write(f'- {c:.2f} {where} {t}\n')
    print('applied:', {k: v for k, v in total.items() if k != 'flagged'}, 'flagged:', total['flagged'], '->', rp)


if __name__ == '__main__':
    main()
