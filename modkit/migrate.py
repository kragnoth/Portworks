"""migrate: probe replacements for symbols that disappeared between two versions (old vs new Minecraft/NeoForge sources).

Inputs: new index (target libs + ref mod files), old index (old libs). For each break found in a ref file (jx findings
+ imports that no longer exist) it proposes ranked replacements:
  api-diff   same parameter+return types under another name (rename), same signature in a related class (moved)
  class      same simple name in another package, or the class whose member names overlap the old class most (renamed)
  nested     nested class/field whose name shares tokens with the old field (Capabilities.ItemHandler -> Capabilities.Item.BLOCK)
  learned    pairs harvested from finished ports (ref vs ported file, or any --pair OLD NEW mod checkouts): renames,
             class moves, call-shape rewrites (.getInt(k) -> .getIntOr(k, 0)), changed override parameter lists
"""
import os, re, json, difflib
from collections import Counter, defaultdict
import jx

IDENT = re.compile(r'[A-Za-z_]\w*')
GENERIC = {'get', 'set', 'is', 'has', 'to', 'as', 'add', 'on', 'can', 'do'}


def simple(t):
    return t.rpartition('.')[2] if t else t


def ptuple(m):
    return tuple(simple(x) for x in m['p'])


def tokens(name):
    return {w.lower() for w in re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', name)}


class Prober:
    def __init__(self, new, old, learned=None):
        self.new, self.old, self.learned = new, old, learned or {'members': {}, 'classes': {}}
        try:
            import mapdb
            self.mapdb = None if os.environ.get('MODKIT_NO_MAPDB') else mapdb.MapDB()
        except Exception:
            self.mapdb = None
        self._sig = None
        self._members = None

    # ---- indexes
    def sigmap(self):
        if self._sig is None:
            self._sig = defaultdict(list)
            for fq, t in self.new.types.items():
                if not fq.startswith(('net.minecraft', 'net.neoforged')): continue
                for n, ms in t['methods'].items():
                    for m in ms: self._sig[(ptuple(m), simple(m['ret']))].append((fq, n, m))
        return self._sig

    def memberset(self, idx, fq):
        t = idx.types[fq]
        return set(t['methods']) | set(t['fields']) | set(t['consts'])

    def new_member_index(self):
        if self._members is None:
            self._members = defaultdict(set)
            for fq, t in self.new.types.items():
                if not fq.startswith(('net.minecraft', 'net.neoforged')): continue
                for n in set(t['methods']) | set(t['fields']) | set(t['consts']): self._members[n].add(fq)
        return self._members

    # ---- classes
    def probe_class(self, fq):
        out = []
        sname = simple(fq)
        for c in self.new.simple.get(sname, []):
            out.append((90, c, 'moved package'))
        r = self.mapdb.classes.get(fq) if self.mapdb else None
        if r and r['new']:
            x = r['new'][0]
            out.append((96 if x['conf'] >= 0.7 else 85, x['to'].replace('/', '.').replace('$', '.'), f"mapdb {x['why']}"))
        lc = self.learned['classes'].get(fq)
        if lc:
            for new, n in lc.items(): out.append((95, new, f'learned x{n}'))
        if not out and fq in self.old.types:
            ms = self.memberset(self.old, fq)
            if len(ms) >= 3:
                idxm = self.new_member_index()
                cnt = Counter()
                for m in ms:
                    for c in idxm.get(m, ()): cnt[c] += 1
                for c, k in cnt.most_common(3):
                    nm = self.memberset(self.new, c)
                    j = k / len(ms | nm)
                    if j >= 0.45 and self.new.types[c]['kind'] == self.old.types[fq]['kind']:
                        out.append((int(60 * j / 0.45 if j < 1 else 100), c, f'member overlap {k}/{len(ms)}'))
        out.sort(key=lambda x: -x[0])
        return out[:3]

    # ---- methods
    def old_sigs(self, cls, name, nargs=None):
        res = []
        order, _ = self.old.hierarchy(cls) if cls in self.old.types else ([], False)
        for c in order:
            for m in self.old.types[c]['methods'].get(name, []):
                if nargs is None or jx.arity_ok(m, nargs): res.append((c, m))
        return res

    def probe_method(self, cls, name, nargs):
        out = []
        olds = self.old_sigs(cls, name, nargs) or self.old_sigs(cls, name)
        order, _ = self.new.hierarchy(cls)
        pkg = cls.rpartition('.')[0]
        ntok = tokens(name) - GENERIC
        for oc, om in olds[:2]:
            key = (ptuple(om), simple(om['ret']))
            hits = [(fq, n) for fq, n, m in self.sigmap().get(key, []) if n != name and fq in order]
            # same name + signature on another class: the method moved (PacketDistributor.sendToServer ->
            # ClientPacketDistributor.sendToServer), so a same-signature sibling is not a safe rename
            moved = sorted({fq for fq, n, m in self.sigmap().get(key, []) if n == name and fq not in order})
            for fq in moved[:2]:
                out.append((95, f'{simple(fq)}.{name}', 'same name and signature in another class (moved)'))
            for fq, n in hits:
                tn = tokens(n) - GENERIC
                ov = bool(tn & ntok) and len(tn & ntok) / max(1, len(tn | ntok)) >= 0.34
                uniq = len(hits) == 1
                trivial = len(key[0]) == 0 and key[1] in ('boolean', 'int', 'void', 'float', 'double', 'long', 'String')
                sc = 100 if uniq and (ov or not trivial) else (80 if ov else 30)
                if moved: sc = min(sc, 60)
                out.append((sc, f'{simple(fq)}.{n}', f'same signature ({", ".join(key[0])})->{key[1]}' + ('' if uniq else f', {len(hits)} candidates')))
            # instance method of the first parameter's class (static helper became a method)
            if om['p']:
                pc = self.new.resolve(om['p'][0], self.old.types[oc]['file'], []) if oc in self.old.types else None
                pcs = self.new.simple.get(simple(om['p'][0]), [])
                for pcls in pcs:
                    for n, ms in self.new.types[pcls]['methods'].items():
                        for m in ms:
                            if ptuple(m) == ptuple(om)[1:] and simple(m['ret']) == simple(om['ret']) and (tokens(n) & ntok or ptuple(m)):
                                out.append((85 if tokens(n) & ntok or n != name else 70, f'{simple(pcls)}.{n}', f'now a method of {simple(pcls)}'))
            # codec on a parameter/return type (NBT helpers -> Codec)
            for tn in list(ptuple(om)) + [simple(om['ret'])]:
                for pcls in self.new.simple.get(tn, [])[:2]:
                    for f in ('CODEC', 'STREAM_CODEC'):
                        if f in self.new.types[pcls]['fields']: out.append((45, f'{simple(pcls)}.{f}', 'codec on a related type'))
            a = set(ptuple(om)) | {simple(om['ret'])}
            for c in order:
                for n, ms in self.new.types[c]['methods'].items():
                    if n == name: continue
                    for m in ms:
                        b = set(ptuple(m)) | {simple(m['ret'])}
                        if len(a) >= 2 and len(a & b) / len(a | b) >= 0.6 and tokens(n) & ntok:
                            out.append((60, f'{simple(c)}.{n}', f'similar signature ({", ".join(ptuple(m))})->{simple(m["ret"])}'))
        # similar names: the class, its hierarchy, and same-package classes (Item vs ItemStack)
        pool = [(c, n) for c in order for n in self.new.types[c]['methods']]
        pool += [(c, n) for c, t in self.new.types.items() if c.rpartition('.')[0] == pkg and c not in order for n in t['methods']]
        for c, n in pool:
            if n == name: continue
            r = difflib.SequenceMatcher(None, name, n).ratio()
            if r >= (0.6 if c in order else 0.75): out.append((int(40 + 30 * r) if c in order else int(30 + 35 * r), f'{simple(c)}.{n}', f'similar name {r:.2f}'))
        for n, k in (self.learned['members'].get(name) or {}).items():
            out.append((98 if k >= 2 else 92, f'*.{n}', f'learned x{k}'))
        out += self.mapdb_cands(cls, name, nargs)
        return self.rank(out)

    def _owners(self, cls):
        try:
            return self.old.hierarchy(cls)[0] if cls in self.old.types else [cls]
        except Exception:
            return [cls]

    def mapdb_cands(self, cls, name, nargs=None):
        """Evidence from the permanent API map (vanilla/NeoForge's own call sites), as (score, label, why)."""
        out = []
        if not self.mapdb:
            return out
        for r in self.mapdb.lookup(self._owners(cls), name, nargs):
            for x in r['new']:
                owner, _, nname = x['key'].partition(':')[0].rpartition('.')
                same = nargs is not None and x.get('np') == nargs
                out.append((int(round(x['conf'] * 100)), f"{simple(owner.replace('/', '.').replace('$', '.'))}.{nname}",
                            f"mapdb {x['why']}" + (', same arity' if same else '')))
        return out

    def probe_field(self, cls, name):
        out = self.mapdb_cands(cls, name)
        order, _ = self.new.hierarchy(cls)
        oldt = None
        if cls in self.old.types:
            for c in self.old.hierarchy(cls)[0]:
                if name in self.old.types[c]['fields']: oldt = self.old.types[c]['fields'][name]['t']; break
        tk = tokens(name)
        for c in order:
            t = self.new.types[c]
            for f, d in t['fields'].items():
                if f != name and oldt and simple(d['t']) == simple(oldt) and (tokens(f) & tk or len(t['fields']) <= 6):
                    out.append((85, f'{simple(c)}.{f}', f'same type {simple(oldt)}'))
            for nest, nfq in t['nested'].items():
                if tokens(nest) & tk:
                    nt = self.new.types[nfq]
                    for f in list(nt['fields']) + nt['consts'][:6]:
                        out.append((70 if tokens(f) & tk else 55, f'{simple(c)}.{nest}.{f}', 'nested class with matching name'))
            for f in difflib.get_close_matches(name, list(t['fields']) + t['consts'], n=2, cutoff=0.6):
                if f != name: out.append((60, f'{simple(c)}.{f}', 'similar name'))
        for n, k in (self.learned['members'].get(name) or {}).items():
            out.append((98, f'*.{n}', f'learned x{k}'))
        return self.rank(out)

    def probe_override(self, cls, name, ptypes):
        out = []
        order, _ = self.new.hierarchy(cls)
        olds = []
        for c in order[1:]:
            if c in self.old.types:
                for m in self.old.types[c]['methods'].get(name, []):
                    if len(m['p']) == len(ptypes): olds.append((c, m))
        for c in order[1:]:
            for n, ms in self.new.types[c]['methods'].items():
                for m in ms:
                    a, b = {simple(x) for x in ptypes}, set(ptuple(m))
                    if not a or not b: continue
                    j = len(a & b) / len(a | b)
                    if n == name and j >= 0.3: out.append((99, f'{simple(c)}.{n}({", ".join(m["p"])}) -> {m["ret"]}', f'same name, params changed (overlap {j:.1f})'))
                    elif n != name and tokens(n) & (tokens(name) - GENERIC) and j >= 0.4:
                        out.append((int(40 + 40 * j), f'{simple(c)}.{n}({", ".join(m["p"])}) -> {m["ret"]}', 'renamed/replaced override'))
                    elif n != name and j >= 0.85 and len(a) >= 3:
                        out.append((55, f'{simple(c)}.{n}({", ".join(m["p"])}) -> {m["ret"]}', 'same parameters, other name'))
        for n, k in (self.learned['members'].get(name) or {}).items():
            out.append((98, f'*.{n}', f'learned x{k}'))
        return self.rank(out), olds

    @staticmethod
    def rank(out):
        best = {}
        for s, c, why in out:
            if c not in best or s > best[c][0]: best[c] = (s, c, why)
        return sorted(best.values(), key=lambda x: -x[0])[:3]


# ---------------------------------------------------------------- learning from the project's own ported files
# ---------------------------------------------------------------- learning from finished ports
CALL = re.compile(r'\.([a-zA-Z_]\w*)\s*\(')
DECL = re.compile(r'^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|protected|private|static|final|abstract|synchronized|default)\s+)*'
                  r'(?:<[^>]+>\s+)?[\w<>\[\],.? ]+?\s+(\w+)\s*\(([^()]*)\)\s*(?:throws [\w., ]+)?\s*\{?\s*$')
KEYWORDS = {'true', 'false', 'null', 'new', 'this', 'super', 'instanceof', 'return'}


def split_args(s, i):
    """s[i] is just after '('; returns (args, index of the closing ')') or (None, i)."""
    depth, cur, args, q = 0, '', [], None
    while i < len(s):
        c = s[i]
        if q:
            cur += c
            if c == q and s[i - 1] != '\\': q = None
        elif c in '"\'': q = c; cur += c
        elif c in '([{': depth += 1; cur += c
        elif c in ')]}':
            if c == ')' and depth == 0:
                if cur.strip() or args: args.append(cur.strip())
                return args, i
            depth -= 1; cur += c
        elif c == ',' and depth == 0 and cur.count('<') <= cur.count('>'): args.append(cur.strip()); cur = ''
        else: cur += c
        i += 1
    return None, i


def calls(line):
    """[(name, args, start of '.name', index of ')')] for every '.name(...)' on the line."""
    out = []
    for m in CALL.finditer(line):
        a, e = split_args(line, m.end())
        if a is not None: out.append((m.group(1), a, m.start(), e))
    return out


def _template(oargs, nname, nargs):
    """new call written in terms of the old call's arguments ($1..$n); None unless every old argument is reused."""
    if not oargs: return None
    used = set()
    def sub(x):
        for k, a in enumerate(oargs):
            if a and a == x: used.add(k); return f'${k + 1}'
        for k, a in enumerate(oargs):
            if a and len(a) > 2:
                pat = r'(?<![\w$])' + re.escape(a) + r'(?!\w)'
                if re.search(pat, x): used.add(k); x = re.sub(pat, f'${k + 1}', x)
        return x
    t = [sub(x) for x in nargs]
    return f'.{nname}(' + ', '.join(t) + ')' if len(used) == len(oargs) else None


def context_free(tpl):
    """True when a rewrite template needs no local variable (only $n, literals, Types / CONSTANTS)."""
    body = re.sub(r'"[^"]*"', '', tpl.split('(', 1)[1])
    return not any(w not in KEYWORDS for w in re.findall(r'(?<![\w$.])([a-z]\w*)', body))


def apply_template(tpl, args):
    return re.sub(r'\$(\d+)', lambda m: args[int(m.group(1)) - 1] if int(m.group(1)) <= len(args) else m.group(0), tpl)


def _ptypes(params):
    out = []
    for p in params.split(','):
        p = re.sub(r'@\w+(\([^)]*\))?\s*', '', p).replace('final ', '').strip()
        if not p: continue
        t = p.rsplit(None, 1)[0] if ' ' in p else p
        out.append(re.sub(r'<.*>', '', t).split('.')[-1].strip())
    return ','.join(out)


def java_roots(d):
    """a mod checkout -> {'main': .../src/main/java, ...}; a plain source dir -> {'main': d}."""
    src = os.path.join(d, 'src')
    if os.path.isdir(src):
        r = {s: os.path.join(src, s, 'java') for s in os.listdir(src) if os.path.isdir(os.path.join(src, s, 'java'))}
        if r: return r
    return {'main': d}


def _learn_file(a, b, acc):
    members, classes, rewrites, decls, seen = acc
    for l in a:
        if not l.lstrip().startswith(('import ', '//', '*', '/*')):
            for n, ar, _, _ in calls(l): seen[f'{n}/{len(ar)}'] += 1
    sm = difflib.SequenceMatcher(None, [x.strip() for x in a], [x.strip() for x in b], autojunk=False)
    # class moves: imports that changed, matched by simple name (independent of line alignment)
    ia = {l.strip().rstrip(';').split()[-1] for l in a if l.startswith('import ') and not l.startswith('import static')}
    ib = {l.strip().rstrip(';').split()[-1] for l in b if l.startswith('import ') and not l.startswith('import static')}
    added = defaultdict(list)
    for x in ib - ia: added[x.rpartition('.')[2]].append(x)
    for x in ia - ib:
        hit = added.get(x.rpartition('.')[2])
        if hit and len(hit) == 1: classes[x][hit[0]] += 1
    # overridden / declared methods whose parameter list changed (single-line declarations)
    da, db = defaultdict(list), defaultdict(list)
    for l in a:
        m = DECL.match(l)
        if m and not l.strip().startswith(('return', 'new ', 'else', 'if', 'throw')): da[m.group(1)].append(m.group(2).strip())
    for l in b:
        m = DECL.match(l)
        if m and not l.strip().startswith(('return', 'new ', 'else', 'if', 'throw')): db[m.group(1)].append(m.group(2).strip())
    for name, ps in da.items():
        if len(ps) == 1 and len(db.get(name, ())) == 1 and _ptypes(ps[0]) != _ptypes(db[name][0]):
            decls[f'{name}({_ptypes(ps[0])})'][db[name][0]] += 1
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != 'replace' or i2 - i1 != j2 - j1: continue
        for x, y in zip(a[i1:i2], b[j1:j2]):
            if x.lstrip().startswith(('import ', '//', '*', '/*')): continue
            # single identifier substitutions (member / type renames)
            ta, tb = Counter(IDENT.findall(x)), Counter(IDENT.findall(y))
            dA, dB = ta - tb, tb - ta
            if len(dA) == 1 and len(dB) == 1 and sum(dA.values()) == 1 and sum(dB.values()) == 1:
                o, n = next(iter(dA)), next(iter(dB))
                dotted = lambda t, line: re.search(r'[.:]\s*' + re.escape(t) + r'\b', line) is not None
                camel = lambda t: t[0].isupper() and not t.isupper()
                if o != n and len(o) > 3 and len(n) > 3 and ((dotted(o, x) and dotted(n, y)) or (camel(o) and camel(n))):
                    members[o][n] += 1
            # call-shape rewrites: .old(a, b) -> .new(<expr of a, b>)
            cy = [(n, ar) for n, ar, _, _ in calls(y)]
            for n, ar, _, _ in calls(x):
                if (n, ar) in cy: continue
                for n2, a2 in cy:
                    if n2 != n and n2.lower()[:3] != n.lower()[:3]: continue
                    t = _template(ar, n2, a2)
                    if t and t != f'.{n}(' + ', '.join(f'${k + 1}' for k in range(len(ar))) + ')':
                        rewrites[f'{n}/{len(ar)}'][t] += 1
                        break


def harvest_pairs(pairs, lib_names=None, min_count=1):
    """pairs: [(old_root, new_root)] - mod checkouts or source dirs (files paired by package path).
    lib_names: if given, keep only rewrites / overrides / renames of names that exist in the OLD Minecraft / NeoForge
    sources (drops each mod's own refactors)."""
    acc = (defaultdict(Counter), defaultdict(Counter), defaultdict(Counter), defaultdict(Counter), Counter())
    n_pairs = 0
    for old, new in pairs:
        ro, rn = java_roots(old), java_roots(new)
        for set_name, rnew in rn.items():
            rold = ro.get(set_name)
            if not rold: continue
            for dp, _, fs in os.walk(rnew):
                for f in fs:
                    if not f.endswith('.java'): continue
                    rel = os.path.relpath(os.path.join(dp, f), rnew)
                    po = os.path.join(rold, rel)
                    if not os.path.exists(po): continue
                    n_pairs += 1
                    _learn_file(open(po, encoding='utf8', errors='replace').read().splitlines(),
                                open(os.path.join(dp, f), encoding='utf8', errors='replace').read().splitlines(), acc)
    members, classes, rewrites, decls, seen = acc
    # a rewrite must cover a real share of that call's uses in the old code (drops Map.get vs Registry.get)
    rewrites = {k: c for k, c in rewrites.items() if sum(c.values()) >= .4 * seen.get(k, 0)}
    # templates calling a mod's own helper (rKey(..)) don't transfer
    rewrites = {k: Counter({t: v for t, v in c.items() if not re.search(r'(?<![\w.$])[a-z]\w*\(', t.split('(', 1)[1])}) for k, c in rewrites.items()}
    rewrites = {k: c for k, c in rewrites.items() if c}
    keep = (lambda k: True) if lib_names is None else (lambda k: k.split('/')[0].split('(')[0] in lib_names)
    lib_cls = (lambda k: True) if lib_names is None else (lambda k: k.startswith(('net.minecraft', 'net.neoforged', 'com.mojang')))
    return {
        'members': {o: dict(c.most_common(2)) for o, c in members.items() if keep(o) and sum(c.values()) >= min_count},
        'classes': {o: dict(c.most_common(2)) for o, c in classes.items() if lib_cls(o) and sum(c.values()) >= min_count},
        'rewrites': {k: dict(c.most_common(3)) for k, c in rewrites.items() if keep(k) and sum(c.values()) >= min_count},
        'decls': {k: dict(c.most_common(2)) for k, c in decls.items() if keep(k) and sum(c.values()) >= min_count},
        'pairs': n_pairs,
    }


def harvest(ref_roots, proj_roots):
    """the project's own port: reference (original) sources vs ported sources."""
    return harvest_pairs([(r, p) for r in ref_roots for p in proj_roots])


def merge_learned(*ds):
    out = {'members': {}, 'classes': {}, 'rewrites': {}, 'decls': {}, 'pairs': 0}
    for d in ds:
        if not d: continue
        out['pairs'] += d.get('pairs', 0)
        for k in ('members', 'classes', 'rewrites', 'decls'):
            for o, c in (d.get(k) or {}).items():
                dst = out[k].setdefault(o, {})
                for n, v in c.items(): dst[n] = dst.get(n, 0) + v
    return out


def best_rewrite(learned, name, nargs, min_count=3, dominance=.8):
    """(template, count, share, context_free) of the dominant learned rewrite for .name(n args), or None."""
    c = (learned.get('rewrites') or {}).get(f'{name}/{nargs}')
    if not c: return None
    tpl, n = max(c.items(), key=lambda kv: kv[1])
    tot = sum(c.values())
    if n < min_count or n / tot < dominance: return None
    return tpl, n, n / tot, context_free(tpl)


# ---------------------------------------------------------------- driver
def migrate_files(cfg, new_idx, old_idx, files, learned, show_all=False):
    pr = Prober(new_idx, old_idx, learned)
    ck = jx.Checker(new_idx)
    lines, edits = [], defaultdict(list)
    for f in files:
        rf = os.path.realpath(f)
        fi = new_idx.files.get(rf)
        if not fi and '/src/main/java/' in rf:
            # a copy outside MODKIT_REF (e.g. a hand-off kit's create-ref/): use the indexed snapshot file at the same package path
            pkg_rel = rf.split('/src/main/java/', 1)[1]
            for r in cfg.ref_java:
                alt = os.path.realpath(os.path.join(r, pkg_rel))
                if alt in new_idx.files:
                    if open(alt, 'rb').read() != open(rf, 'rb').read():
                        lines.append(f'WRN COPY_DIFFERS {f} (using snapshot {alt})')
                    rf, fi = alt, new_idx.files[alt]; break
        if not fi: lines.append(f'WRN NOT_INDEXED {f}'); continue
        refs = tuple(os.path.realpath(r) for r in cfg.ref_java)
        rel = cfg.rel(rf) if not rf.startswith(refs) else os.path.relpath(rf, refs[0]).replace('com/simibubi/create/', '', 1)
        # imports no longer present
        text = open(rf, encoding='utf8', errors='replace').read().splitlines()
        for ln, line in enumerate(text, 1):
            m = re.match(r'import\s+(static\s+)?([\w.]+?)(\.\*)?;', line)
            if not m or m.group(1) or m.group(3): continue
            fq = m.group(2)
            if not fq.startswith(('net.minecraft', 'net.neoforged', 'com.mojang')): continue
            pk = fq.rpartition('.')[0]
            known_pkg = any(t.startswith(pk + '.') for t in new_idx.types)
            if fq in new_idx.types or not known_pkg: continue
            c = pr.probe_class(fq)
            if c: lines.append(f'{rel}:{ln} CLASS {fq} -> ' + ' | '.join(f'{x[1]} [{x[0]} {x[2]}]' for x in c)); edits[rf].append(('class', fq, c[0]))
            else: lines.append(f'{rel}:{ln} CLASS {fq} -> (no candidate; removed?)')
        # learned call rewrites (from finished ports): every call whose name/arity has a dominant learned rewrite
        for ln, line in enumerate(text, 1):
            if line.lstrip().startswith(('import', '//', '*')): continue
            for name, args, st, en in calls(line):
                br = best_rewrite(learned, name, len(args))
                if not br: continue
                tpl, n, share, free = br
                # `Type.$n` was learned from constant arguments (e.g. Direction.UP): only apply it to a bare constant,
                # never to a variable / expression (StructureTransform's `rotationAxis` became `Direction.rotationAxis`)
                if any(not re.fullmatch(r'[A-Z][A-Z0-9_]*', args[int(k) - 1].strip())
                       for k in re.findall(r'\b[A-Z]\w*\.\$(\d+)', tpl) if int(k) <= len(args)):
                    continue
                newcall = apply_template(tpl, args)
                lines.append(f'{rel}:{ln} REWRITE .{name}({", ".join(args)}) -> {newcall} [learned x{n} {share:.0%}'
                             + ('' if free else '; uses a local: check the name') + ']')
                if free and n >= 5 and share >= .85: edits[rf].append(('rewrite', ln, name, len(args), tpl))
        ck.check_file(rf)
    seen = set()
    for k, ex in ck.extra.items():
        p, ln, code, msg = k
        if code not in ('NO_MEMBER', 'ARITY', 'OVERRIDE', 'CTOR', 'UNRESOLVED') or not ex: continue
        refs2 = tuple(os.path.realpath(r) for r in cfg.ref_java)
        rel = os.path.relpath(p, refs2[0]).replace('com/simibubi/create/', '', 1) if p.startswith(refs2) else cfg.rel(p)
        kind, cls = ex.get('kind'), ex.get('cls')
        if kind == 'method':
            c = pr.probe_method(cls, ex['name'], ex['nargs'])
            olds = pr.old_sigs(cls, ex['name'], ex['nargs'])
            oldtxt = f" (old: {olds[0][1]['ret']} {ex['name']}({', '.join(olds[0][1]['p'])}))" if olds else ''
            new = pr.new.methods(cls, ex['name'])[0]
            newtxt = ' new overloads: ' + '; '.join(f"({', '.join(m['p'])})" for _, m in new[:3]) if new else ''
            lines.append(f"{rel}:{ln} METHOD {simple(cls)}.{ex['name']}{oldtxt}{newtxt} -> " + (' | '.join(f'{x[1]} [{x[0]} {x[2]}]' for x in c) or '(no candidate)'))
            mapdb_ok = c and 'mapdb' in c[0][2] and 'same arity' in c[0][2] and c[0][0] >= 90 and (len(c) == 1 or c[1][0] <= c[0][0] - 10)
            if c and (mapdb_ok or ('learned' in c[0][2] and c[0][0] >= 98) or (c[0][0] == 100 and (len(c) == 1 or c[1][0] < 100))):
                edits[p].append(('method', ex['name'], c[0][1].rpartition('.')[2], ln))
        elif kind == 'field':
            c = pr.probe_field(cls, ex['name'])
            lines.append(f"{rel}:{ln} FIELD {simple(cls)}.{ex['name']} -> " + (' | '.join(f'{x[1]} [{x[0]} {x[2]}]' for x in c) or '(no candidate)'))
        elif kind == 'override':
            c, olds = pr.probe_override(cls, ex['name'], ex['ptypes'])
            o = f" old({', '.join(olds[0][1]['p'])})->{olds[0][1]['ret']}" if olds else ''
            lines.append(f"{rel}:{ln} OVERRIDE {simple(cls)}.{ex['name']}({', '.join(simple(x) for x in ex['ptypes'])}){o} -> " + (' | '.join(f'{x[1]} [{x[0]} {x[2]}]' for x in c) or '(no candidate; removed?)'))
            key = f"{ex['name']}({','.join(re.sub(r'<.*>', '', x).split('.')[-1] for x in ex['ptypes'])})"
            ld = (learned.get('decls') or {}).get(key)
            if ld:
                lp, ln_ = max(ld.items(), key=lambda kv: kv[1])
                lines.append(f"{rel}:{ln}   learned x{ln_} new params: ({lp})")
        elif kind == 'ctor':
            lines.append(f"{rel}:{ln} CTOR {msg}")
    return lines, edits


def apply_edits(edits, out_dir):
    """high-confidence 1:1 renames only: rename on the reported line (methods) / whole file (classes)."""
    done = []
    for path, es in edits.items():
        txt = open(path, encoding='utf8', errors='replace').read()
        lines = txt.split('\n')
        n = 0
        for e in es:
            if e[0] == 'rewrite':
                _, ln, name, na, tpl = e
                line = lines[ln - 1]
                for cn, args, st, en in calls(line):
                    if cn == name and len(args) == na:
                        lines[ln - 1] = line[:st] + apply_template(tpl, args) + line[en + 1:]; n += 1
                        break
                continue
            if e[0] == 'method':
                _, old, new, ln = e
                l2 = re.sub(r'\b%s\s*\(' % re.escape(old), new + '(', lines[ln - 1], count=1)
                if l2 != lines[ln - 1]: lines[ln - 1] = l2; n += 1
            elif e[0] == 'class' and (e[2][2].startswith('moved') or (e[2][2].startswith(('mapdb moved', 'mapdb renamed')) and e[2][0] >= 90) or (e[2][2].startswith('learned x') and (int(e[2][2].split('x')[1]) >= 2 or simple(e[1]) == simple(e[2][1])))):
                old, new = e[1], e[2][1]
                so, sn = simple(old), simple(new)
                body = '\n'.join(lines)
                body = body.replace('import ' + old + ';', 'import ' + new + ';')
                if so != sn: body = re.sub(r'(?<![\w.])%s\b' % re.escape(so), sn, body)
                lines = body.split('\n'); n += 1
        if n:
            dest = os.path.join(out_dir, os.path.basename(path))
            os.makedirs(out_dir, exist_ok=True)
            open(dest, 'w').write('\n'.join(lines)); done.append((dest, n))
    return done
