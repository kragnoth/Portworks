#!/usr/bin/env python3
"""modkit: static checks and porting helpers for NeoForge mod projects. See MODKIT.md. Needs: pip install tree-sitter tree-sitter-java"""
import argparse, json, os, re, shutil, subprocess, sys, zipfile
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jx

CFG_NAME = 'modkit.json'
ID_RE = re.compile(r'^#?[a-z0-9_.\-]+:[a-z0-9_/.\-]+$')


# ------------------------------------------------------------------ config
def find_cfg(start):
    d = os.path.abspath(start)
    while True:
        if os.path.exists(os.path.join(d, CFG_NAME)): return os.path.join(d, CFG_NAME)
        p = os.path.dirname(d)
        if p == d: return None
        d = p


def read_env_file(path):
    out = {}
    for ln in open(path, encoding='utf8', errors='replace'):
        m = re.match(r'\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)=(.*)$', ln.strip())
        if m: out[m.group(1)] = os.path.expandvars(m.group(2).strip().strip('"').strip("'"))
    return out


def cmd_env(a):
    """`modkit env PATH`: link an env file (the hand-off kit's env.sh) so every modkit run reads it: writes
    .modkit_env.sh (gitignored) in the project root. Without PATH: show what modkit resolves."""
    c = Cfg(a.cfg)
    if a.path:
        vals = read_env_file(a.path)
        dest = os.path.join(c.root, '.modkit_env.sh')
        open(dest, 'w').write(f'# written by `modkit env {os.path.abspath(a.path)}`\n' +
                              ''.join(f'export {k}="{v}"\n' for k, v in vals.items()))
        print(f'wrote {dest} ({len(vals)} var(s))')
        for k, v in vals.items(): os.environ[k] = v
    for k in sorted(x for x in os.environ if x.startswith('MODKIT_')):
        print(f"{k}={os.environ[k]}{'' if os.path.exists(os.environ[k]) else '  (missing)'}")
    return 0


class Cfg:
    def __init__(self, path=None):
        path = path or find_cfg('.')
        if not path: sys.exit('modkit: no modkit.json found (run: modkit init)')
        self.path = path
        self.root = os.path.dirname(path)
        d = json.load(open(path))
        # env files (shell "export K=V" lines, e.g. the hand-off kit's env.sh linked with `modkit env PATH`): fill unset
        # env vars first, so the kit's paths hold in every new shell without `source`
        for ef in [os.environ.get('MODKIT_ENV_FILE', '')] + d.get('env_files', ['.modkit_env.sh']):
            ef = ef if not ef or os.path.isabs(ef) else os.path.join(self.root, ef)
            if ef and os.path.isfile(ef):
                for k, v in read_env_file(ef).items():
                    if not os.environ.get(k): os.environ[k] = v
        # "env_defaults": {"MODKIT_MC": "../src/mc26", ...} fills unset env vars (relative paths: from the config dir),
        # so a checkout with the usual source layout needs no exports
        for k, v in d.get('env_defaults', {}).items():
            if not os.environ.get(k):
                os.environ[k] = v if os.path.isabs(v) else os.path.normpath(os.path.join(self.root, v))
        g = lambda k, dflt=None: d.get(k, dflt)
        self.fly = os.path.expandvars(d['fly_root']) if d.get('fly_root') else ''
        ab = lambda p: p if os.path.isabs(p) else os.path.normpath(os.path.join(self.root, os.path.expandvars(os.path.expanduser(p))))
        self.d = d
        self.namespace = g('namespace')
        self.java = [ab(p) for p in g('java_roots', ['src/main/java'])]
        self.res = [ab(p) for p in g('resource_roots', ['src/main/resources'])]
        self.gen = [ab(p) for p in g('generated_roots', [])]
        self.libs = [ab(p) for p in g('lib_sources', [])]  # Minecraft, NeoForge, other mods' sources
        # indexed when present, never required (Catnip / Ponder / Flywheel sources: bash tools/libs/fetch.sh)
        self.opt_libs = [ab(p) for p in g('optional_lib_sources', [])]
        self.patches = [ab(p) for p in g('neo_patches', [])]
        self.ref_java = [ab(p) for p in g('ref_java', [])]
        self.ref_res = [ab(p) for p in g('ref_resources', [])]
        self.ref_ns = g('ref_namespace', self.namespace)
        self.base_pkg = g('base_package', '')
        self.target = g('target', '26.1')
        self.cache = ab(g('cache_dir', '.modkit_cache'))
        self.tooling = g('index_tooling_roots', [])
        self.old_libs = [ab(p) for p in g('old_lib_sources', [])]
        self.old_patches = [ab(p) for p in g('old_neo_patches', [])]
        self.learned_path = ab(g('learned_file', 'modkit_learned.json'))

    def index(self, extra=()):
        idx = jx.Index()
        miss = [r for r in self.libs if not os.path.isdir(r)]
        if miss or not self.libs:
            print('modkit: WARNING lib source dirs missing (set lib_sources or env vars): ' + ', '.join(miss or ['<none configured>']) + ' - checks will be blind; ' + ENV_HINT, file=sys.stderr)
        for r in self.libs + self.opt_libs + self.java + list(extra):
            if os.path.isdir(r): idx.add_root(r, self.cache)
        for p in self.patches:
            if os.path.isdir(p): idx.load_patches(p)
        return idx

    def old_index(self):
        idx = jx.Index()
        miss = [r for r in self.old_libs if not os.path.isdir(r)]
        if miss or not self.old_libs:
            print('modkit: WARNING old_lib_sources missing: ' + ', '.join(miss or ['<none configured>']), file=sys.stderr)
        for r in self.old_libs:
            if os.path.isdir(r): idx.add_root(r, self.cache)
        for p in self.old_patches:
            if os.path.isdir(p): idx.load_patches(p)
        return idx

    def java_files(self):
        out = []
        for r in self.java:
            for dp, _, fs in os.walk(r):
                out += [os.path.join(dp, f) for f in fs if f.endswith('.java')]
        return sorted(out)

    def rel(self, p):
        for r in self.java + self.res + self.gen:
            if p.startswith(r): return os.path.relpath(p, r)
        return os.path.relpath(p, self.root)


def out_lines(lines, args, title):
    cnt = Counter(l.split()[1] for l in lines)
    mx = getattr(args, 'max', 150)
    print(f"# {title}: {len(lines)} finding(s) " + ' '.join(f'{k}={v}' for k, v in sorted(cnt.items())))
    for l in lines[:mx]: print(l)
    if len(lines) > mx: print(f'... +{len(lines) - mx} more (use --max N)')
    return 1 if any(l.startswith('ERR') for l in lines) else 0


# ------------------------------------------------------------------ init
def cmd_init(a):
    root = os.path.abspath(a.dir)
    d = {'namespace': '', 'java_roots': [], 'resource_roots': [], 'lib_sources': ['<minecraft source dir>', '<neoforge source dir>'],
         'neo_patches': ['<neoforge patches dir, optional>'], 'target': '26.1', 'base_package': ''}
    gp = os.path.join(root, 'gradle.properties')
    if os.path.exists(gp):
        m = re.search(r'^mod_id\s*=\s*(\S+)', open(gp).read(), re.M)
        if m: d['namespace'] = m.group(1)
    for j in ('src/main/java',):
        if os.path.isdir(os.path.join(root, j)): d['java_roots'].append(j)
    for r in ('src/main/resources', 'src/generated/resources'):
        if os.path.isdir(os.path.join(root, r)): d['resource_roots'].append(r)
    bp = ''
    for r in d['java_roots']:
        for dp, dn, fs in os.walk(os.path.join(root, r)):
            if any(f.endswith('.java') for f in fs):
                bp = os.path.relpath(dp, os.path.join(root, r)).replace(os.sep, '.'); break
        break
    d['base_package'] = bp
    json.dump(d, open(os.path.join(root, CFG_NAME), 'w'), indent=2)
    print('wrote', os.path.join(root, CFG_NAME), '- fill in lib_sources (and ref_* for porting)')


# ------------------------------------------------------------------ sig / imports
ENV_HINT = 'run `modkit env <kit>/env.sh` (rewrites .modkit_env.sh for this machine)'


def missing_env(c, ref=False):
    """lib (and optionally ref) source dirs that are configured but not on this machine."""
    dirs = list(c.libs) + (list(c.ref_java) if ref else [])
    return [d for d in dirs if not os.path.isdir(d)] or ([] if c.libs else ['<lib_sources not configured>'])


def cmd_sig(a):
    c = Cfg(a.cfg)
    miss = missing_env(c)
    if miss:  # without Minecraft / NeoForge sources every inherited type looks unresolved: refuse, don't flood
        return out_lines([f"ERR SKIPPED sig: source dirs missing ({', '.join(miss)}); {ENV_HINT}"], a, 'sig')
    idx = c.index()
    files = [os.path.abspath(f) for f in a.files] if a.files else c.java_files()
    res = jx.run_check(idx, files)
    if a.only: res = [r for r in res if r[2] in a.only.split(',')]
    lines = [f"ERR {code} {c.rel(p)}:{ln} {msg}" for p, ln, code, msg in res]
    return out_lines(lines, a, 'sig')


def cmd_imports(a):
    c = Cfg(a.cfg)
    idx = c.index()
    pkgs = {t.rpartition('.')[0] if not idx.types[t]['outer'] else None for t in idx.types}
    pkgs.discard(None)
    pkgs |= {fi['pkg'] for fi in idx.files.values()}

    def check(name, wild):
        """None = cannot verify (package not indexed), True = exists, False = missing."""
        if name in idx.types: return True
        if wild and (name in pkgs or any(t.startswith(name + '.') for t in idx.types)): return True
        parts = name.split('.')
        for i in range(len(parts) - 1, 0, -1):
            pre = '.'.join(parts[:i])
            if pre in idx.types: return False  # class found, member / nested missing
            # known package + class-like segment that isn't indexed (``pkg.MissingClass.Nested``)
            if pre in pkgs and parts[i][:1].isupper() and pre + '.' + parts[i] not in idx.types: return False
        pk = name if wild else name.rpartition('.')[0]
        return False if pk in pkgs else None

    lines = []
    files = [os.path.abspath(f) for f in a.files] if a.files else c.java_files()
    for f in files:
        fi = idx.files.get(os.path.realpath(f))
        if not fi: continue
        text = open(f, encoding='utf8', errors='replace').read()
        body = re.sub(r'^import[^\n]*\n', '', text, flags=re.M)
        for ln, line in enumerate(text.splitlines(), 1):
            m = re.match(r'import\s+(static\s+)?([\w.]+?)(\.\*)?;', line)
            if not m: continue
            st, name, wild = m.group(1), m.group(2), bool(m.group(3))
            if st:
                cls = name if wild else name.rpartition('.')[0]
                ok = check(cls, False)
                if ok is False: lines.append(f'ERR UNRESOLVED_IMPORT {c.rel(f)}:{ln} static import class {cls}')
                elif ok and not wild:
                    mem = name.rpartition('.')[2]
                    order, comp = idx.hierarchy(cls)
                    if comp and not any(mem in idx.types[x]['methods'] or mem in idx.types[x]['fields'] or mem in idx.types[x]['consts'] or mem in idx.types[x]['nested'] for x in order) and not any(mem in idx.patched.get(x, ()) for x in order):
                        lines.append(f'ERR UNRESOLVED_IMPORT {c.rel(f)}:{ln} static member {name}')
                continue
            if check(name, wild) is False:
                lines.append(f'ERR UNRESOLVED_IMPORT {c.rel(f)}:{ln} {name}{".*" if wild else ""}')
            if not wild:
                simple = name.rpartition('.')[2]
                if not re.search(r'\b%s\b' % re.escape(simple), body):
                    lines.append(f'WRN UNUSED_IMPORT {c.rel(f)}:{ln} {name}')
    return out_lines(lines, a, 'imports')


# ------------------------------------------------------------------ registry scan
def scan_registry(c):
    """{'block': {name: const}, 'item': {...}, 'other': {...}} from DeferredRegister declarations and register calls."""
    reg = {'block': {}, 'item': {}, 'be': {}, 'other': {}}
    consts, nolot = {}, set()
    texts = []
    for f in c.java_files():
        texts.append(open(f, encoding='utf8', errors='replace').read())
    full = '\n'.join(texts)
    kind_of = {}
    for m in re.finditer(r'DeferredRegister(?:\.(\w+))?(?:<([^;=]*?)>)?\s+(\w+)\s*=', full):
        sub, gen, var = m.group(1), (m.group(2) or ''), m.group(3)
        k = 'block' if sub == 'Blocks' or gen.strip().startswith('Block>') or gen.strip() == 'Block' else \
            'item' if sub == 'Items' or gen.strip() == 'Item' else \
            'be' if 'BlockEntityType' in gen else 'other'
        kind_of[var] = k
    for m in re.finditer(r'(?:(\w+)\s*=\s*)?(\w+)\.(register\w*)\(\s*([A-Za-z_][\w.]*|"[^"]+")', full):
        const, var, meth, arg = m.groups()
        if var not in kind_of: continue
        k = kind_of[var]
        if arg.startswith('"'):
            name = arg.strip('"')
            if meth == 'registerSimpleBlockItem': k = 'item'
        elif meth == 'registerSimpleBlockItem':
            cname = arg.rpartition('.')[2]
            name = next((n for n, cn in reg['block'].items() if cn == cname), None)
            k = 'item'
            if name is None: continue
        else:
            continue
        reg[k][name] = const or name
        if const:
            consts[const] = name
            seg = full[m.start():m.start() + 600]
            if 'noLootTable' in seg.split(';')[0]: nolot.add(name)
    _scan_helpers(texts, kind_of, reg, nolot)
    _scan_dyed(full, kind_of, reg)
    reg['nolot'] = nolot
    return reg, full


DYE_NAMES = ('white orange magenta light_blue yellow lime pink gray light_gray cyan purple blue brown green red '
             'black').split()


def _scan_dyed(full, kind_of, reg):
    """Dyed variants registered in a loop over DyeColor (Create's DyedBlockList), e.g.
    `MAP.put(colour, BLOCKS.registerBlock(colour.getSerializedName() + "_valve_handle", ...))`: all 16 ids. Block items
    from the same map count too: `MAP.forEach((c, b) -> ITEMS.registerSimpleBlockItem(b))` or `...(MAP.get(c))`."""
    maps = {}
    for m in re.finditer(r'(?:(\w+)\.put\(\s*\w+\s*,\s*)?(\w+)\.(register\w*)\(\s*(?:"([a-z0-9_/]*)"\s*\+\s*)?'
                         r'\w+\.getSerializedName\(\)\s*(?:\+\s*"([a-z0-9_/]*)")?', full):
        mp, var, meth, pre, suf = m.groups()
        if var not in kind_of or meth == 'registerSimpleBlockItem': continue
        names = [(pre or '') + d + (suf or '') for d in DYE_NAMES]
        for n in names: reg[kind_of[var]].setdefault(n, n)
        if mp: maps[mp] = names
    for mp, names in maps.items():
        if re.search(r'\b' + re.escape(mp) + r'\b[^;]{0,200}?registerSimpleBlockItem', full) or \
                re.search(r'registerSimpleBlockItem\(\s*(?:\w+\.)?' + re.escape(mp) + r'\.get\(', full):
            for n in names: reg['item'].setdefault(n, n)


def _split_args(s, start):
    """Arguments of the call whose '(' is at s[start]; returns ([arg strings], end index)."""
    depth, i, cur, args, q = 0, start, [], [], None
    while i < len(s):
        ch = s[i]
        if q:
            cur.append(ch)
            if ch == '\\': cur.append(s[i + 1]); i += 1
            elif ch == q: q = None
        elif ch in '"\'':
            q = ch; cur.append(ch)
        elif ch in '([{':
            depth += 1
            if depth > 1: cur.append(ch)
        elif ch in ')]}':
            depth -= 1
            if depth == 0:
                args.append(''.join(cur).strip()); return args, i
            cur.append(ch)
        elif ch == ',' and depth == 1:
            args.append(''.join(cur).strip()); cur = []
        else:
            cur.append(ch)
        i += 1
    return args, i


METHOD_HDR = re.compile(r'(\w+)\s*\(([^()]*)\)\s*(?:throws[^{;]*)?\{')


def _scan_helpers(texts, kind_of, reg, nolot=None):
    """Registrations hidden in helper methods: `Foo cube(String id) { return BLOCKS.registerBlock(id, ...) }` called as
    `cube("cut_x")`. Finds helpers whose parameter is passed as the id to a DeferredRegister.register* call, then
    collects string literals passed at that position. Blocks found this way also count as items when the helper's file
    registers block items from a variable (registerSimpleBlockItem(block)). Heuristic, one level of indirection."""
    helpers = {}
    for txt in texts:
        for m in re.finditer(r'(\w+)\.(register\w*)\(\s*(?:"([a-z0-9_/]*)"\s*\+\s*)?([A-Za-z_]\w*)(?:\s*\+\s*"([a-z0-9_/]*)")?\s*,', txt):
            var, meth, pre_lit, arg, suf_lit = m.groups()
            if var not in kind_of or meth == 'registerSimpleBlockItem': continue
            hdr = None
            for h in METHOD_HDR.finditer(txt, 0, m.start()):
                hdr = h
            if hdr is None: continue
            params = [x.strip().split()[-1] for x in hdr.group(2).split(',') if x.strip()]
            if arg in params and hdr.group(1) not in ('if', 'for', 'while', 'switch', 'catch'):
                items_too = bool(re.search(r'registerSimpleBlockItem\(\s*[a-z]\w*\s*\)', txt))
                no_loot = 'noLootTable' in txt[m.start():m.start() + 600].split(';')[0]
                helpers.setdefault(hdr.group(1), []).append(
                    (params.index(arg), kind_of[var], items_too, pre_lit or '', suf_lit or '', no_loot))
    if not helpers: return
    pat = re.compile(r'\b(' + '|'.join(map(re.escape, helpers)) + r')\s*\(')
    for txt in texts:
        for m in pat.finditer(txt):
            pre = txt[max(0, m.start() - 40):m.start()]
            if re.search(r'(?:\w+\s+)$', pre) and re.search(r'\b(?:void|static|private|public|protected|[A-Z]\w*>?)\s+$', pre):
                continue  # the declaration itself
            args, _ = _split_args(txt, m.end() - 1)
            # one helper (or constructor, e.g. AllFluids.Placeable) can register several things from one id
            for pos, kind, items_too, pre_lit, suf_lit, no_loot in helpers[m.group(1)]:
                if pos < len(args) and re.fullmatch(r'"[a-z0-9_/.]+"', args[pos]):
                    name = pre_lit + args[pos].strip('"') + suf_lit
                    reg[kind].setdefault(name, name)
                    if no_loot and kind == 'block' and nolot is not None: nolot.add(name)
                    if kind == 'block' and items_too: reg['item'].setdefault(name, name)


def jfind(roots, sub, rel):
    for r in roots:
        for s in ([sub] if isinstance(sub, str) else sub):
            p = os.path.join(r, s, rel)
            if os.path.exists(p): return p
    return None


def cmd_assets(a):
    c = Cfg(a.cfg)
    ns = c.namespace
    reg, full = scan_registry(c)
    L = []
    E = lambda code, where, msg, sev='ERR': L.append(f'{sev} {code} {where} {msg}')
    A = lambda rel: jfind(c.res + c.gen, 'assets/' + ns, rel)
    D = lambda sub, rel: jfind(c.res + c.gen, ['data/' + ns + '/' + s for s in (sub if isinstance(sub, list) else [sub])], rel)
    has_items_dir = any(os.path.isdir(os.path.join(r, 'assets', ns, 'items')) for r in c.res + c.gen)
    lang = {}
    for r in c.res + c.gen:
        p = os.path.join(r, 'assets', ns, 'lang', 'en_us.json')
        if os.path.exists(p): lang.update(json.load(open(p)))

    def model_ok(mid, where, seen=None):
        if ':' in mid: n, _, p = mid.partition(':')
        else: n, p = 'minecraft', mid
        if n != ns: return
        f = A('models/' + p + '.json')
        if not f: E('MISSING_MODEL', where, f'{mid}'); return
        check_model(f, where)

    done = set()

    def check_model(f, where):
        if f in done: return
        done.add(f)
        try: d = json.load(open(f))
        except Exception as e: E('BAD_JSON', c.rel(f), str(e)); return
        rel = c.rel(f)
        if 'parent' in d:
            p = d['parent']; n, _, pp = (p.partition(':') if ':' in p else ('minecraft', '', p))
            if n == ns:
                pf = A('models/' + pp + '.json')
                if not pf: E('MISSING_PARENT', rel, p)
                else: check_model(pf, where)
        for k, t in (d.get('textures') or {}).items():
            if isinstance(t, str) and not t.startswith('#'):
                n, _, pp = t.partition(':') if ':' in t else ('minecraft', '', t)
                if n == ns and not A('textures/' + pp + '.png'): E('MISSING_TEXTURE', rel, f'{k}={t}')
        if 'model' in d and isinstance(d['model'], str) and d.get('loader', '').endswith('obj'):
            n, _, pp = d['model'].partition(':')
            of = A(pp) if n == ns else None
            if n == ns and not of: E('MISSING_OBJ', rel, d['model'])
            elif of:
                for ln in open(of, errors='replace'):
                    if ln.startswith('mtllib'):
                        mt = os.path.join(os.path.dirname(of), ln.split(None, 1)[1].strip())
                        if not os.path.exists(mt): E('MISSING_MTL', c.rel(of), ln.strip())

    # blocks
    for b in sorted(reg['block']):
        w = f'block:{b}'
        bs = A(f'blockstates/{b}.json')
        if not bs: E('MISSING_BLOCKSTATE', w, '')
        else:
            d = json.load(open(bs))
            models = []
            def collect(x):
                if isinstance(x, dict):
                    if 'model' in x and isinstance(x['model'], str): models.append(x['model'])
                    for v in x.values(): collect(v)
                elif isinstance(x, list):
                    for v in x: collect(v)
            collect(d)
            for m in models: model_ok(m, w)
        if f'block.{ns}.{b}' not in lang: E('MISSING_LANG', w, f'block.{ns}.{b}', 'WRN')
        if b not in reg['nolot'] and not D(['loot_table/blocks', 'loot_tables/blocks'], b + '.json'): E('MISSING_LOOT', w, '', 'WRN')
    # items
    for i in sorted(reg['item']):
        w = f'item:{i}'
        if has_items_dir:
            f = A(f'items/{i}.json')
            if not f: E('MISSING_ITEM_DEF', w, '')
            else:
                d = json.load(open(f)); mods = []
                def coll(x):
                    if isinstance(x, dict):
                        if isinstance(x.get('model'), str): mods.append(x['model'])
                        for v in x.values(): coll(v)
                    elif isinstance(x, list):
                        for v in x: coll(v)
                coll(d)
                for m in mods: model_ok(m, w)
        else:
            if not A(f'models/item/{i}.json'): E('MISSING_ITEM_MODEL', w, '')
        if f'item.{ns}.{i}' not in lang and f'block.{ns}.{i}' not in lang: E('MISSING_LANG', w, f'item.{ns}.{i}', 'WRN')
    # all other models in the project (catches orphan breakage too)
    for r in c.res + c.gen:
        md = os.path.join(r, 'assets', ns, 'models')
        for dp, _, fs in os.walk(md):
            for f in fs:
                if f.endswith('.json'): check_model(os.path.join(dp, f), 'models')
    # lang keys for things that are not registered
    for k in lang:
        m = re.match(r'(block|item)\.%s\.([a-z0-9_]+)$' % re.escape(ns), k)
        if m and m.group(2) not in reg['block'] and m.group(2) not in reg['item']: E('LANG_UNREGISTERED', k, '', 'WRN')
    # data: recipes, tags, loot
    known_items = set(reg['block']) | set(reg['item'])
    def tag_exists(t):
        n, _, p = t.lstrip('#').partition(':')
        return any(jfind(c.res + c.gen, [f'data/{ns}/tags/{k}' for k in ('item', 'block', 'items', 'blocks', 'entity_type', 'fluid', 'worldgen/biome')], p + '.json') for _ in [0])
    for r in c.res + c.gen:
        for sub in ('recipe', 'recipes', 'loot_table', 'loot_tables', 'tags'):
            base = os.path.join(r, 'data', ns, sub)
            for dp, _, fs in os.walk(base):
                for f in fs:
                    if not f.endswith('.json'): continue
                    fp = os.path.join(dp, f)
                    try: d = json.load(open(fp))
                    except Exception as e: E('BAD_JSON', c.rel(fp), str(e)); continue
                    kinds = []
                    def walk(x, key=None):
                        if isinstance(x, dict):
                            if x.get('required') is False and sub == 'tags':
                                return  # optional tag entry: may name an id / tag that isn't ported yet
                            for k, v in x.items(): walk(v, k)
                        elif isinstance(x, list):
                            for v in x: walk(v, key)
                        elif isinstance(x, str) and ID_RE.match(x):
                            kinds.append((key, x))
                    walk(d)
                    for key, x in kinds:
                        n, _, p = x.lstrip('#').partition(':')
                        if n != ns: continue
                        if key == 'type':
                            if not re.search(r'"%s"' % re.escape(p), full): E('UNKNOWN_TYPE', c.rel(fp), x)
                        elif x.startswith('#'):
                            if not tag_exists(x): E('MISSING_TAG', c.rel(fp), x)
                        elif sub == 'tags' and not re.search(r'/tags/(blocks?|items?)(/|$)', dp.replace(os.sep, '/')):
                            # tags of other registries (entity types, Create's mounted storage types, ...): the id
                            # isn't a block / item, so look for its registered name in the source, like UNKNOWN_TYPE
                            if '/tags/entity_type' not in dp.replace(os.sep, '/') and not re.search(r'"%s"' % re.escape(p), full):
                                E('UNKNOWN_ID', c.rel(fp), x)
                        elif sub == 'tags' or key in ('item', 'id', 'result', 'ingredient', 'ingredients', 'values', 'name', 'items') or key is None:
                            if p not in known_items:
                                if key in ('item', 'id', 'result', 'ingredient', 'ingredients', 'values', 'name', 'items') or sub == 'tags':
                                    E('UNKNOWN_ID', c.rel(fp), x)
    return out_lines(L, a, f'assets ns={ns} blocks={len(reg["block"])} items={len(reg["item"])}')


# ------------------------------------------------------------------ port-data / port-assets
def out_root(c, a):
    """Write target for port-assets / port-data: the project's first resource root, or --out DIR (a staging tree laid
    out like a resource root, e.g. handoff/X/src/main/resources) for hand-off tasks."""
    return os.path.abspath(a.out) if getattr(a, 'out', None) else c.res[0]


def append_json_keys(path, add, compact=False):
    """Adds top-level keys to a JSON object file without reformatting what is there (new file if missing).
    compact=True writes each value on one line (sounds.json style)."""
    if not add: return 0
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'w', encoding='utf8').write('{\n}\n')
    txt = open(path, encoding='utf8').read().rstrip()
    assert txt.endswith('}'), path
    body = txt[:-1].rstrip()
    sep = ',' if body.rstrip() != '{' else ''
    parts = []
    for k, v in add.items():
        val = json.dumps(v, ensure_ascii=False) if compact else json.dumps(v, ensure_ascii=False, indent=2).replace('\n', '\n  ')
        parts.append(f'\n  {json.dumps(k)}: {val}')
    open(path, 'w', encoding='utf8').write(body + sep + ','.join(parts) + '\n}\n')
    json.load(open(path, encoding='utf8'))
    return len(add)


def in_project(c, rel):
    """True if resources-relative path rel already exists in any project resource root (so staging skips it)."""
    return any(os.path.exists(os.path.join(r, rel)) for r in c.res)


def conv_ingredients(x):
    if isinstance(x, dict):
        if set(x) == {'item'}: return x['item']
        if set(x) == {'tag'}: return '#' + x['tag']
        return {k: conv_ingredients(v) for k, v in x.items()}
    if isinstance(x, list): return [conv_ingredients(v) for v in x]
    return x


DIRMAP = {'recipes': 'recipe', 'loot_tables': 'loot_table', 'advancements': 'advancement', 'structures': 'structure',
          'tags/items': 'tags/item', 'tags/blocks': 'tags/block', 'tags/entity_types': 'tags/entity_type', 'tags/fluids': 'tags/fluid'}


def tag_in_project(c, ns, path):
    for r in c.res + c.gen:
        for k in ('item', 'block', 'items', 'blocks', 'entity_type', 'entity_types', 'fluid', 'fluids', 'worldgen/biome'):
            if os.path.exists(os.path.join(r, 'data', ns, 'tags', k, path + '.json')): return True
    return False


def cmd_port_data(a):
    c = Cfg(a.cfg)
    ns, rns = c.namespace, c.ref_ns
    reg, _ = scan_registry(c)
    have = set(reg['block']) | set(reg['item'])
    assume = set(a.assume or [])
    kinds = a.kinds.split(',')
    rows, blockers = [], Counter()
    only_blocker = Counter()
    ok_files = []
    for r in c.ref_res:
        for kind in kinds:
            for src in (kind, kind + 's', DIRMAP.get(kind, kind), DIRMAP.get(kind + 's', kind)):
                base = os.path.join(r, 'data', rns, src)
                for dp, _, fs in os.walk(base):
                    for f in fs:
                        if not f.endswith('.json'): continue
                        fp = os.path.join(dp, f)
                        if a.glob and not glob_match(a.glob, os.path.relpath(fp, base)): continue
                        try: d = json.load(open(fp))
                        except Exception: continue
                        ids = []
                        def walk(x, key=None):
                            if isinstance(x, dict):
                                for k, v in x.items(): walk(v, k)
                            elif isinstance(x, list):
                                for v in x: walk(v, key)
                            elif isinstance(x, str):
                                y = ('#' + x.lstrip('#')) if key == 'tag' else x
                                if ID_RE.match(y): ids.append(y)
                        walk(d)
                        miss = []
                        for x in ids:
                            n, _, p = x.lstrip('#').partition(':')
                            if n != rns: continue
                            if x.startswith('#'):
                                if not tag_in_project(c, ns, p): miss.append('#' + p)
                                continue
                            if p in have or p in assume or any(re.fullmatch(s, p) for s in assume): continue
                            if p == d.get('type', '').partition(':')[2] or x == d.get('type'): continue
                            miss.append(p)
                        miss = sorted(set(miss))
                        rel = os.path.relpath(fp, base)
                        if miss and a.optional_missing and 'tag' in kind and isinstance(d.get('values'), list):
                            # tags: unported entries become {"id", "required": false}; the tag loads now and fills
                            # in as blocks get ported (a required entry naming an unknown id breaks the whole tag)
                            mset = set(miss)
                            def opt(v):
                                vid = v if isinstance(v, str) else v.get('id', '')
                                n, _, pp = vid.lstrip('#').partition(':')
                                key = ('#' + pp) if vid.startswith('#') else pp
                                return {'id': vid, 'required': False} if n == rns and key in mset else v
                            d = dict(d, values=[opt(v) for v in d['values']])
                            ok_files.append((kind, fp, base, rel, d))
                            continue
                        if miss:
                            for m in miss: blockers[m] += 1
                            if len(miss) == 1: only_blocker[miss[0]] += 1
                            rows.append((kind, rel, miss))
                        else:
                            ok_files.append((kind, fp, base, rel, d))
                break
    print(f'# port-data kinds={a.kinds}: {len(ok_files)} portable, {len(rows)} blocked')
    print('# blockers (item: recipes blocked / recipes unlocked by it alone):')
    for m, n in blockers.most_common(a.top):
        print(f'  {m}: {n} / {only_blocker[m]}')
    if a.copy:
        n = 0
        dest_root = out_root(c, a)
        for kind, fp, base, rel, d in ok_files:
            dk = DIRMAP.get(kind, kind) if c.target != '1.20' else kind
            if kind in ('recipe', 'recipes'):
                d = conv_ingredients(d) if a.convert else d
            dest_root = out_root(c, a)
            dest = os.path.join(dest_root, 'data', ns, dk, rel)
            if (os.path.exists(dest) or in_project(c, os.path.join('data', ns, dk, rel))) and not a.force: continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            txt = json.dumps(d, indent=2) + '\n'
            if rns != ns: txt = txt.replace(rns + ':', ns + ':')
            open(dest, 'w').write(txt); n += 1
        print(f'# copied {n} file(s) into {dest_root}/data/{ns}')
    else:
        print('# dry run; add --copy [--convert] to write portable files')


def glob_match(pat, rel):
    """--glob: comma-separated shell globs (*chassis*,*sail*) or, if it is not one, a regex searched in the path."""
    import fnmatch
    if any(ch in pat for ch in '*?[') and not pat.startswith('^'):
        return any(fnmatch.fnmatch(rel, g.strip()) or fnmatch.fnmatch(os.path.basename(rel), g.strip())
                   for g in pat.split(','))
    return re.search(pat, rel) is not None


def cmd_port_assets(a):
    c = Cfg(a.cfg)
    ns, rns = c.namespace, c.ref_ns
    copied = []
    def ref(rel):
        for r in c.ref_res:
            p = os.path.join(r, 'assets', rns, rel)
            if os.path.exists(p): return p
        return None
    def put(rel, srcp, text=None):
        dest = os.path.join(out_root(c, a), 'assets', ns, rel)
        if in_project(c, os.path.join('assets', ns, rel)) and not a.force: return
        if os.path.exists(dest) and not a.force: return
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if text is not None: open(dest, 'w').write(text)
        else: shutil.copy(srcp, dest)
        copied.append(rel)
    seen = set()
    def model(mid):
        n, _, p = mid.partition(':') if ':' in mid else ('minecraft', '', mid)
        if n != rns or ('m', p) in seen: return
        seen.add(('m', p))
        f = ref('models/' + p + '.json')
        if not f: print('  missing ref model', mid); return
        d = json.load(open(f))
        txt = open(f).read().replace(rns + ':', ns + ':') if rns != ns else open(f).read()
        put('models/' + p + '.json', f, txt)
        if 'parent' in d: model(d['parent'])
        for t in (d.get('textures') or {}).values():
            if isinstance(t, str) and t.startswith(rns + ':'): tex(t.partition(':')[2])
        if isinstance(d.get('model'), str) and d['model'].startswith(rns + ':'):
            op = d['model'].partition(':')[2]
            of = ref(op)
            if of:
                put(op, of)
                base = os.path.dirname(of)
                for ln in open(of, errors='replace'):
                    if ln.startswith('mtllib'):
                        mt = ln.split(None, 1)[1].strip()
                        put(os.path.join(os.path.dirname(op), mt), os.path.join(base, mt))
    def tex(p, optional=False):
        if ('t', p) in seen: return
        seen.add(('t', p))
        for ext in ('.png', '.png.mcmeta'):
            f = ref('textures/' + p + ext)
            if f: put('textures/' + p + ext, f)
            elif ext == '.png' and not optional: print('  missing ref texture', p)
        # connected textures: a CT sprite shift on <name> reads the sheet <name>_connected (AllSpriteShifts)
        if not p.endswith('_connected'): tex(p + '_connected', optional=True)
    def walk_models(x):
        if isinstance(x, dict):
            if isinstance(x.get('model'), str): model(x['model'])
            for v in x.values(): walk_models(v)
        elif isinstance(x, list):
            for v in x: walk_models(v)
    reflang = {}
    for r in c.ref_res:
        p = os.path.join(r, 'assets', rns, 'lang', 'en_us.json')
        if os.path.exists(p): reflang.update(json.load(open(p)))
    newlang = {}
    # sounds: sounds.json entries (merged, not reformatted), their .ogg files and subtitle keys
    if getattr(a, 'sound', None):
        refsounds = {}
        for r in c.ref_res:
            p = os.path.join(r, 'assets', rns, 'sounds.json')
            if os.path.exists(p): refsounds.update(json.load(open(p)))
        sp = os.path.join(out_root(c, a), 'assets', ns, 'sounds.json')
        have = {}
        for r in c.res + ([out_root(c, a)] if getattr(a, 'out', None) else []):
            p = os.path.join(r, 'assets', ns, 'sounds.json')
            if os.path.exists(p): have.update(json.load(open(p)))
        add = {}
        for nm in a.sound:
            e = refsounds.get(nm)
            if e is None: print('  no sound event', nm); continue
            if nm not in have or a.force: add[nm] = json.loads(json.dumps(e).replace(f'"{rns}:', f'"{ns}:'))
            for snd in e.get('sounds', []):
                sname = snd if isinstance(snd, str) else snd.get('name', '')
                if isinstance(snd, dict) and snd.get('type') == 'event': continue
                sn, _, spath = sname.partition(':') if ':' in sname else ('minecraft', '', sname)
                if sn != rns: continue
                f = ref('sounds/' + spath + '.ogg')
                if f: put('sounds/' + spath + '.ogg', f)
                else: print('  missing ref sound file', sname)
            sub = e.get('subtitle')
            if sub and sub in reflang: newlang[sub.replace(f'{rns}.', f'{ns}.', 1)] = reflang[sub]
        if append_json_keys(sp, add, compact=True): copied += [f'sounds.json {k}' for k in add]
    # particles: particles/<name>.json and the sprites it lists
    for nm in getattr(a, 'particle', None) or []:
        f = ref(f'particles/{nm}.json')
        if not f: print('  no particle definition', nm); continue
        put(f'particles/{nm}.json', f, open(f).read().replace(rns + ':', ns + ':') if rns != ns else None)
        for tx in json.load(open(f)).get('textures', []):
            tn, _, tp = tx.partition(':') if ':' in tx else ('minecraft', '', tx)
            if tn == rns: tex('particle/' + tp)
    for nm in a.names:
        bs = ref(f'blockstates/{nm}.json')
        if bs:
            walk_models(json.load(open(bs)))
            put(f'blockstates/{nm}.json', bs, open(bs).read().replace(rns + ':', ns + ':') if rns != ns else None)
        idf = ref(f'items/{nm}.json')
        if idf:
            walk_models(json.load(open(idf)))
            put(f'items/{nm}.json', idf, open(idf).read().replace(rns + ':', ns + ':') if rns != ns else None)
        im = ref(f'models/item/{nm}.json')
        if im: model(f'{rns}:item/{nm}')
        if not (bs or idf or im): print('  nothing found for', nm)
        for pre in ('block', 'item'):
            k = f'{pre}.{rns}.{nm}'
            if k in reflang: newlang[f'{pre}.{ns}.{nm}'] = reflang[k]
        for k, v in reflang.items():
            if k.startswith((f'block.{rns}.{nm}.', f'item.{rns}.{nm}.')): newlang[k.replace(f'.{rns}.', f'.{ns}.', 1)] = v
        if a.loot:
            for r in c.ref_res:
                for sub in ('loot_table', 'loot_tables'):
                    lp = os.path.join(r, 'data', rns, sub, 'blocks', nm + '.json')
                    if os.path.exists(lp):
                        dest = os.path.join(out_root(c, a), 'data', ns, 'loot_table', 'blocks', nm + '.json')
                        if not (os.path.exists(dest) or in_project(c, os.path.join('data', ns, 'loot_table', 'blocks', nm + '.json'))) or a.force:
                            os.makedirs(os.path.dirname(dest), exist_ok=True)
                            open(dest, 'w').write(open(lp).read().replace(rns + ':', ns + ':')); copied.append('data/loot ' + nm)
    lp = os.path.join(c.res[0], 'assets', ns, 'lang', 'en_us.json')
    cur = json.load(open(lp)) if os.path.exists(lp) else {}
    added = {k: v for k, v in newlang.items() if k not in cur}
    if getattr(a, 'out', None):  # staging: write only the new keys; `modkit install` merges them
        lp = os.path.join(out_root(c, a), 'assets', ns, 'lang', 'en_us.json')
        cur = json.load(open(lp)) if os.path.exists(lp) else {}
    if added:
        cur.update(added)
        os.makedirs(os.path.dirname(lp), exist_ok=True)
        json.dump(cur, open(lp, 'w'), indent=2, ensure_ascii=False); open(lp, 'a').write('\n')
    print(f'# port-assets: copied {len(copied)} file(s), {len(added)} lang key(s)')
    for x in copied: print('  +', x)


# ------------------------------------------------------------------ scope
def cmd_scope(a):
    c = Cfg(a.cfg)
    base = c.base_pkg
    ref_files = {}
    for r in c.ref_java:
        for dp, _, fs in os.walk(r):
            for f in fs:
                if f.endswith('.java'):
                    p = os.path.join(dp, f)
                    ref_files[os.path.relpath(p, r).replace(os.sep, '/')[:-5].replace('/', '.')] = p
    mine = {}
    for f in c.java_files():
        for r in c.java:
            if f.startswith(r): mine[os.path.relpath(f, r).replace(os.sep, '/')[:-5].replace('/', '.')] = f
    mine_simple = {k.rpartition('.')[2]: k for k in mine}
    starts = []
    for n in a.targets:
        n0 = n.replace('\\', '/')
        for pre in ('src/main/java/', 'com/simibubi/create/'):  # accept a repo-style path (Create/src/main/java/...)
            if pre in n0: n0 = n0.split(pre, 1)[1]
        n0 = n0.removesuffix('.java').replace('/', '.')
        hit = [k for k in ref_files if k == n0 or k.endswith('.' + n0)]
        starts += hit
        if not hit:
            simple = [k for k in ref_files if k.rpartition('.')[2] == n0.rpartition('.')[2]]
            print('  not found in ref:', n, ('(same class name: ' + ', '.join(simple[:3]) + ')') if simple else '')
    seen, order, ext, allref, regs = {}, [], Counter(), Counter(), Counter()
    ign = re.compile(a.ignore) if a.ignore else None
    q = [(s, 0) for s in starts]
    while q:
        k, d = q.pop(0)
        if k in seen: continue
        seen[k] = d
        if d > a.depth or (ign and ign.search(k)): continue
        if d > 0 and re.search(r'\.All[A-Z]\w*$', k):  # registry classes: checked member-wise below, not traversed
            order.append((k, d, 0)); continue
        p = ref_files[k]
        txt = open(p, encoding='utf8', errors='replace').read()
        body = re.sub(r'^import[^\n]*\n', '', txt, flags=re.M)
        order.append((k, d, txt.count('\n')))
        for m in re.finditer(r'^import\s+(?:static\s+)?([\w.]+?)(?:\.\*)?;', txt, re.M):
            imp = m.group(1)
            if base and imp.startswith(base):
                cls = imp
                while cls and cls not in ref_files: cls = cls.rpartition('.')[0]
                if cls and cls not in seen and (cls in mine or True): 
                    if cls not in mine and cls not in mine_simple.values(): q.append((cls, d + 1))
                    else: seen.setdefault(cls, d + 1)
            elif imp.startswith(('net.createmod', 'com.tterrag', 'dev.engine_room', 'com.jozufozu', 'net.minecraftforge')):
                ext[imp] += 1
        for m in re.finditer(r'\b(All[A-Z]\w+)\.((?:[A-Z][A-Z0-9_]+))\b', body):
            regs[m.group(1) + '.' + m.group(2)] += 1
        for m in re.finditer(r'AllConfigs\.\w+\(\)((?:\.\w+)+)', body):
            regs['config' + m.group(1)] += 1
    missing_regs = []
    for r in regs:
        if r.startswith('config'): missing_regs.append(r); continue
        cls, _, mem = r.partition('.')
        src = mine.get(base + '.' + cls) or next((v for k, v in mine.items() if k.endswith('.' + cls)), None)
        if not src or not re.search(r'\b%s\b' % re.escape(mem), open(src, encoding='utf8', errors='replace').read()):
            missing_regs.append(r)
    print(f'# scope: {len(order)} ref class(es) needed (from {len(starts)} target(s)); depth, lines, class, status')
    tot = 0
    for k, d, n in sorted(order, key=lambda x: (x[1], x[0])):
        st = 'PORTED' if k in mine or k.rpartition('.')[2] in mine_simple else 'MISSING'
        if st == 'MISSING': tot += n
        if st == 'MISSING' or a.all: print(f'  {st:7} d{d} {n:5} {k}')
    print(f'# missing lines to port: {tot}')
    if ext:
        print('# external (needs replacement) imports:')
        for k, n in ext.most_common(15): print(f'  {k} x{n}')
    if missing_regs:
        print('# registry/config members used but not in project:')
        for r in sorted(missing_regs)[:60]: print('  ', r)


# ------------------------------------------------------------------ xform (1.21.1 -> 26.1 mechanical rewrites)
RULES = [
    # (id, regex, replacement, note)   replacement None = flag only
    ('has', r'\b(All(?:Blocks|BlockEntityTypes))\.(\w+)\.has\(((?:[^(),]|\((?:[^()]|\([^()]*\))*\))+)\)', r'\3.is(\1.\2.get())', 'BlockEntry.has -> state.is(X.get())'),
    ('defstate', r'\b(AllBlocks\.\w+)\.getDefaultState\(\)', r'\1.get().defaultBlockState()', ''),
    ('asstack', r'\b(All(?:Blocks|Items)\.\w+)\.asStack\(\)', r'new ItemStack(\1.get())', ''),
    ('isin', r'\b(AllItems\.\w+)\.isIn\(([^()]+)\)', r'\2.is(\1.get())', ''),
    ('isclient', r'(?<=[\w)\]])\.isClientSide\b(?!\()', '.isClientSide()', 'field -> method (also getWorld().isClientSide)'),
    ('random', r'\b(level|world|worldIn)\.random\b(?!\()', r'\1.getRandom()', ''),
    ('iir_pass', r'ItemInteractionResult\.PASS_TO_DEFAULT_BLOCK_INTERACTION', 'InteractionResult.TRY_WITH_EMPTY_HAND', ''),
    ('clone_item', r'getCloneItemStack\(BlockState (\w+), HitResult \w+, LevelReader (\w+), BlockPos (\w+),\s*Player (\w+)\)', r'getCloneItemStack(LevelReader \2, BlockPos \3, BlockState \1, boolean includeData, Player \4)', '26.1: IBlockExtension.getCloneItemStack(level, pos, state, includeData, player); drop the HitResult import (C3, C4)'),
    ('iir', r'\bItemInteractionResult\b', 'InteractionResult', 'also fix imports'),
    ('rl', r'\bResourceLocation\b', 'Identifier', 'net.minecraft.resources.Identifier'),
    ('write', r'void write\(CompoundTag (\w+), HolderLookup\.Provider \w+, boolean (\w+)\)', r'void write(ValueOutput \1, boolean \2)', 'NBT -> ValueOutput; fix body: getXOr(...)'),
    ('read', r'void read\(CompoundTag (\w+), HolderLookup\.Provider \w+, boolean (\w+)\)', r'void read(ValueInput \1, boolean \2)', ''),
    ('getInt', r'\b(\w+)\.getInt\("([^"]+)"\)', r'\1.getIntOr("\2", 0)', 'ValueInput'),
    ('getBool', r'\b(\w+)\.getBoolean\("([^"]+)"\)', r'\1.getBooleanOr("\2", false)', 'ValueInput'),
    ('getFloat', r'\b(\w+)\.getFloat\("([^"]+)"\)', r'\1.getFloatOr("\2", 0)', 'ValueInput'),
    ('onRemove', r'\bvoid onRemove\(', None, 'onRemove -> affectNeighborsAfterRemoval(state, ServerLevel, pos, movedByPiston) (+ BE preRemoveSideEffects)'),
    ('holder', r'InteractionResultHolder', None, 'use(...) returns InteractionResult now'),
    ('hurtbreak', r'hurtAndBreak\([^;]*EquipmentSlot', None, 'hurtAndBreak(int, LivingEntity, InteractionHand|EquipmentSlot)'),
    ('flywheel', r'dev\.engine_room\.flywheel\.(?!lib\.)', None, 'Flywheel (visuals allowed): port the block entity renderer (extract -> submit) first; a visual may sit on top, as in Create'),
    ('catnip', r'net\.createmod\.catnip', None, 'Catnip: run tools/port_imports.py (foundation.lib class if one exists, else the real Catnip import stays)'),
    ('onlyin', r'@OnlyIn\(', None, 'OnlyIn is gone in 26.1'),
]


def load_rules(c):
    rules = list(RULES)
    rp = os.path.join(c.root, 'modkit_rules.json') if c else None
    if not (rp and os.path.exists(rp)):
        # outside creating-minamalism (porting another mod): the shared rules next to this toolkit
        rp = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'modkit_rules.json')
    if rp and os.path.exists(rp):
        for r in json.load(open(rp)):
            rules.append((r['id'], r['regex'], r.get('repl'), r.get('note', '')))
            if r.get('imports'): RULE_IMPORTS[r['id']] = r['imports']
    return rules


# rule id -> imports a rewrite needs ("imports" in modkit_rules.json), added when the rule fires
RULE_IMPORTS = {}


def ensure_imports(txt, imports):
    """Add `import X;` lines that are missing (after the package line / before the first import)."""
    for imp in imports:
        if re.search(r'^import\s+' + re.escape(imp) + r'\s*;', txt, re.M):
            continue
        m = re.search(r'^import\s', txt, re.M)
        if m:
            txt = txt[:m.start()] + f'import {imp};\n' + txt[m.start():]
        else:
            m = re.search(r'^package [^\n]*\n', txt, re.M)
            at = m.end() if m else 0
            txt = txt[:at] + f'\nimport {imp};\n' + txt[at:]
    return txt


def xform_text(txt, rules):
    """apply the mechanical rules; returns (text, [(line, id, note)] review flags, Counter of applied ids)."""
    flags, applied = [], Counter()
    for rid, rx, rep, note in rules:
        if rep is None:
            for m in re.finditer(rx, txt):
                flags.append((txt.count('\n', 0, m.start()) + 1, rid, note))
        else:
            txt, n = re.subn(rx, rep, txt)
            if n:
                applied[rid] += n
                if rid in RULE_IMPORTS: txt = ensure_imports(txt, RULE_IMPORTS[rid])
    return txt, flags, applied


def cmd_xform(a):
    c = Cfg(a.cfg) if find_cfg('.') or a.cfg else None
    rules = load_rules(c)
    if a.out and len(a.files) > 1: os.makedirs(a.out, exist_ok=True)
    for f in a.files:
        orig = open(f, encoding='utf8', errors='replace').read()
        txt, flags, applied = xform_text(orig, rules)
        print(f'# {f}: applied ' + (' '.join(f'{k}x{v}' for k, v in applied.items()) or 'nothing'))
        grp = defaultdict(list)
        for ln, rid, note in flags: grp[(rid, note)].append(ln)
        for (rid, note), lns in grp.items(): print(f'  REVIEW {rid} lines {",".join(map(str, lns[:12]))}: {note}')
        if a.out:
            dest = os.path.join(a.out, os.path.basename(f)) if os.path.isdir(a.out) else a.out
            open(dest, 'w').write(txt); print('  wrote', dest)
        elif a.inplace and txt != orig:
            open(f, 'w').write(txt)


def cmd_port(a):
    """one pass per class: migrate (renames, learned rewrites, class moves) -> xform -> tools/port_imports.py ->
    draft written at its package path in the project, plus ONE compact list of the lines still needing hands.
    Then fix those lines with small edits (don't rewrite the file) and run `check`."""
    import migrate, tempfile, subprocess
    c = Cfg(a.cfg)
    new = c.index(extra=c.ref_java)
    old = c.old_index()
    learned = load_learned(c)
    rules = load_rules(c)
    import portfix, render_port
    pfcfg = portfix.load_portfix(c.root)
    pkgs = {t.rpartition('.')[0] for t in new.types if not new.types[t]['outer']} | {fi['pkg'] for fi in new.files.values()}
    refs = tuple(os.path.realpath(r) for r in c.ref_java)
    files = []
    for t in a.files:
        if os.path.exists(t): files.append(os.path.realpath(t)); continue
        t2 = t.replace('\\', '/'); t2 = t2 if t2.endswith('.java') else t2 + '.java'
        hit = [p for p in new.files if p.replace(os.sep, '/').endswith('/' + t2) and p.startswith(refs)]
        if not hit: print('  not found:', t); continue
        files.append(hit[0])
    lines, edits = migrate.migrate_files(c, new, old, files, learned)
    tmp = tempfile.mkdtemp(prefix='modkit_port_')
    done = dict((os.path.basename(d), n) for d, n in migrate.apply_edits(edits, tmp))
    into = a.into or (c.java[0] if c.java else '.')
    pi = os.path.join(c.root, 'tools', 'port_imports.py')
    for f in files:
        base = os.path.basename(f)
        src = os.path.join(tmp, base) if base in done else f
        real = os.path.realpath(f)
        if '/src/main/java/' in real: pkg_rel = real.split('/src/main/java/', 1)[1]
        else: pkg_rel = next((os.path.relpath(real, r) for r in refs if real.startswith(r)), base)
        dest = os.path.join(into, pkg_rel)
        txt, flags, applied = xform_text(open(src, encoding='utf8', errors='replace').read(), rules)
        if os.path.exists(dest) and not a.force:
            dest = os.path.join(tmp, 'draft', pkg_rel)
            print(f'WRN EXISTS {pkg_rel}: project file kept; draft at {dest} (--force overwrites)')
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        open(dest, 'w').write(txt)
        if os.path.exists(pi): subprocess.run([sys.executable, pi, dest], capture_output=True)
        draft = open(dest, encoding='utf8', errors='replace').read()
        pm = re.search(r'^package\s+([\w.]+);', draft, re.M)
        draft, fixnotes = portfix.apply_all(draft, new, pkgs, pm.group(1) if pm else '', pfcfg, c.java)
        if render_port.is_renderer(draft):
            draft, rnotes = render_port.convert(draft, new, c.ref_java); fixnotes += rnotes
            draft, n2 = portfix.auto_imports(draft, new, pm.group(1) if pm else ''); fixnotes += n2
        open(dest, 'w').write(draft)
        final = draft
        flags = xform_text(final, [r for r in rules if r[2] is None])[1]   # review flags on the final draft only
        fl = final.split('\n')
        print(f'== {pkg_rel} -> {c.rel(dest) if dest.startswith(c.root) else dest}  (auto: {done.get(base, 0)} migrate, '
              + (' '.join(f'{k}x{v}' for k, v in applied.items()) or '0 xform') + ')')
        for n in fixnotes: print(f'  ~ {n}')
        out = []
        for ln, rid, note in flags: out.append((ln, f'REVIEW {rid}: {note}'))
        name = base[:-5]
        for l in lines:
            m = re.match(r'(\S+?):(\d+) (.*)', l)
            if m and m.group(1).endswith('/' + name + '.java') or (m and m.group(1) == name + '.java'):
                out.append((int(m.group(2)), m.group(3)))
        def still_open(ln, msg):
            """drop findings the automatic steps already fixed (judged on the final draft)."""
            line = fl[ln - 1] if 0 < ln <= len(fl) else ''
            m = re.match(r'CLASS ([\w.]+)', msg)
            if m: return ('import ' + m.group(1) + ';') in final
            m = re.match(r'(?:METHOD|FIELD) [\w.]*?\.(\w+)|REWRITE \.(\w+)\(', msg)
            if m: return re.search(r'\b' + (m.group(1) or m.group(2)) + r'\b', line) is not None
            return True
        out = [(ln, msg) for ln, msg in out if still_open(ln, msg)]
        seen = set()
        for ln, msg in sorted(out):
            if (ln, msg) in seen: continue
            seen.add((ln, msg)); print(f'  {ln}: {msg[:a.width]}')
    print('# next: fix the listed lines with small edits (not a full rewrite), then `modkit check`.')


# ------------------------------------------------------------------ check (everything) / release
def cmd_task(a):
    """one hand-off job end to end: install its staging folder, port the task's own classes (+ chosen deps), register
    the registry wiring, copy lang keys, check. Prints what is left (fix lines, dependency classes to decide on)."""
    import glob
    c = Cfg(a.cfg)
    me = [sys.executable, os.path.abspath(__file__)]
    tid = a.id
    md = sorted(glob.glob(os.path.join(c.root, 'docs', 'handoff', tid + '-*.md')))
    sc = os.path.join(c.root, 'docs', 'handoff', 'scope', tid + '.txt')
    if not os.path.exists(sc):
        print(f'no {c.rel(sc)}: run `modkit scope <Create classes>` first'); return 1
    rows = re.findall(r'^\s+MISSING d(\d+)\s+(\d+)\s+([\w.]+)', open(sc).read(), re.M)
    def in_project(fqn):
        return any(os.path.exists(os.path.join(j, *fqn.split('.')) + '.java') for j in c.java)
    skip = re.compile(a.skip) if a.skip else None
    deps = re.compile(a.deps) if a.deps else None
    own, undecided = [], []
    for d, lines, fqn in rows:
        if in_project(fqn) or int(lines) == 0: continue
        if re.search(r'(?:Visual|MovementBehaviour|ActorVisual|Scenes?|PonderPlugin)$', fqn): continue
        if skip and skip.search(fqn): continue
        if d == '0' or (deps and deps.search(fqn)): own.append(fqn)
        else: undecided.append(fqn)
    rel = [f.replace('com.simibubi.create.', '').replace('.', '/') for f in own]
    print(f'# task {tid}: {", ".join(c.rel(m) for m in md) or "(no task file)"}')
    print(f'# port {len(rel)} class(es): ' + ' '.join(r.rpartition('/')[2] for r in rel))
    if a.dry:
        for u in undecided: print(f'  dependency (not ported; --deps to add): {u}')
        return 0
    stage = os.path.join(c.root, 'handoff', tid)
    if os.path.isdir(stage):
        subprocess.run(me + ['install', stage, '--rm'], cwd=c.root)
    if rel:
        subprocess.run(me + ['port', *rel] + (['--force'] if a.force else []), cwd=c.root)
    subprocess.run(me + ['register', '--apply', '--tag', tid], cwd=c.root)
    subprocess.run(me + ['lang', '--copy'], cwd=c.root, capture_output=True)
    r = subprocess.run(me + ['check'], cwd=c.root, capture_output=True, text=True)
    errs = [l for l in r.stdout.splitlines() if l.startswith('ERR')]
    print('# check: ' + str(len(errs)) + ' error(s)')
    for l in r.stdout.splitlines():
        if l.startswith(('ERR', 'WRN TICKER_OVERRIDE', '# ')): print('  ' + l)
    for u in undecided: print(f'  dependency not ported (decide from the task file; --deps to add): {u}')
    print('# next: fix the listed port lines + check errors with small edits, JEI category for new recipe types, '
          'CHANGELOG + README, commit as Kragnoth, push handoff/' + tid)
    return 1 if errs else 0


def cmd_wiring(a):
    """recipe types synced + in JEI, block entities with client work on a server-only ticker (wiring.py)."""
    import wiring
    c = Cfg(a.cfg)
    miss = missing_env(c, ref=True)
    if miss:  # needs Create's reference sources to tell what Create itself syncs / shows in JEI
        return out_lines([f"ERR SKIPPED wiring: source dirs missing ({', '.join(miss)}); {ENV_HINT}"], a, 'wiring')
    return out_lines(wiring.run(c), a, 'wiring')


def cmd_register(a):
    """registry wiring for ported content from Create's Registrate entries (register.py)."""
    import register
    c = Cfg(a.cfg)
    idx = c.index()
    plan = register.run(c, idx, a)
    if a.apply and plan.sounds:
        subprocess.run([sys.executable, os.path.abspath(__file__), 'port-assets', '--sound', *plan.sounds], cwd=c.root)


def cmd_holders(a):
    """HOLDER_ARG: a Holder-typed static field (26.x SoundEvents.ITEM_BREAK, MobEffects.*, ...) passed straight into a
    *Sound( call, where a plain SoundEvent is expected: add .value(). sig does not check argument types."""
    import migrate
    c = Cfg(a.cfg); idx = c.index()
    holders = {}
    for fqn, t in idx.types.items():
        if not fqn.startswith(('net.minecraft', 'net.neoforged')): continue
        for f, info in (t.get('fields') or {}).items():
            if info.get('st') and str(info.get('t', '')).startswith('Holder'):
                holders.setdefault(t['simple'], set()).add(f)
    n = 0
    for root in c.java:
        for dp, _, fs in os.walk(root):
            for fn in fs:
                if not fn.endswith('.java'): continue
                path = os.path.join(dp, fn)
                for ln, line in enumerate(open(path, encoding='utf8', errors='replace'), 1):
                    if 'Sound' not in line: continue
                    for name, args, _, _ in migrate.calls(line):
                        if 'sound' not in name.lower(): continue
                        for arg in args:
                            m = re.fullmatch(r'(\w+)\.([A-Z][A-Z0-9_]*)', arg.strip())
                            if m and m.group(2) in holders.get(m.group(1), ()):
                                print(f'ERR HOLDER_ARG {c.rel(path)}:{ln} {arg.strip()} is a Holder: pass {arg.strip()}.value()'); n += 1
    print(f'# holders: {n} finding(s)')
    return 1 if n else 0


LANG_CALL_RE = re.compile(r'(?:\b\w*Lang\.(?:translate|translateDirect)|\.translate)\(\s*"([A-Za-z0-9_.\-]+)"\)?')
LANG_FULL_RE = re.compile(r'Component\.translatable(?:WithFallback)?\(\s*"([A-Za-z0-9_.\-]+)"\)?')


def cmd_lang(a):
    """Lang keys the Java code uses (CreateLang / LangBuilder .translate("x") -> "<namespace>.x", and
    Component.translatable("full.key")) that en_us.json lacks. Only literal keys; built keys ("boiler." + label) are
    not seen. --copy adds the missing ones that the reference mod's en_us.json has."""
    c = Cfg(a.cfg); ns = c.namespace
    have, ref = {}, {}
    for r in c.res + c.gen:
        p = os.path.join(r, 'assets', ns, 'lang', 'en_us.json')
        if os.path.exists(p): have.update(json.load(open(p, encoding='utf8')))
    for r in c.ref_res:
        p = os.path.join(r, 'assets', c.ref_ns, 'lang', 'en_us.json')
        if os.path.exists(p): ref.update(json.load(open(p, encoding='utf8')))
    used = {}
    for f in c.java_files():
        src = open(f, encoding='utf8', errors='replace').read()
        for rx, pre in ((LANG_CALL_RE, ns + '.'), (LANG_FULL_RE, '')):
            for m in rx.finditer(src):
                key = pre + m.group(1)
                if key.endswith('.') or src[m.end():m.end() + 8].lstrip().startswith('+'): continue  # built key
                used.setdefault(key, (f, src.count('\n', 0, m.start()) + 1))
    missing = sorted(k for k in used if k not in have)
    lines = [f"WRN LANG_MISSING {c.rel(used[k][0])}:{used[k][1]} {k}" + (' (reference has it)' if k in ref else '')
             for k in missing]
    out_lines(lines, a, 'lang')
    if getattr(a, 'copy', False):
        add = {k: ref[k] for k in missing if k in ref}
        if add:
            lp = getattr(a, 'into', None) or os.path.join(c.res[0], 'assets', ns, 'lang', 'en_us.json')
            if not os.path.exists(lp):
                os.makedirs(os.path.dirname(lp), exist_ok=True); open(lp, 'w', encoding='utf8').write('{}\n')
            txt = open(lp, encoding='utf8').read().rstrip()
            assert txt.endswith('}')
            body = txt[:-1].rstrip()
            items = ',\n'.join(f'  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}' for k, v in add.items())
            body += ('\n' if body.strip() == '{' else ',\n') + items
            open(lp, 'w', encoding='utf8').write(body + '\n}\n')
        print(f'# lang: copied {len(add)} key(s) from the reference')
    return 0


def cmd_traps(a):
    """Known traps: flag-only rules in modkit_rules.json marked "check": true, run over the project's sources (code
    that compiles but is wrong, e.g. a Direction passed to an axis-keyed shape map)."""
    c = Cfg(a.cfg)
    rp = os.path.join(c.root, 'modkit_rules.json')
    traps = [r for r in json.load(open(rp))] if os.path.exists(rp) else []
    traps = [(r['id'], re.compile(r['regex']), r.get('note', '')) for r in traps if r.get('check')]
    lines = []
    files = [os.path.abspath(f) for f in a.files] if getattr(a, 'files', None) else c.java_files()
    for f in files:
        text = open(f, encoding='utf8', errors='replace').read()
        for tid, rx, note in traps:
            for m in rx.finditer(text):
                ln = text.count('\n', 0, m.start()) + 1
                src = text[text.rfind('\n', 0, m.start()) + 1:m.start()].lstrip()
                if src.startswith(('//', '*', '/*')) or '//' in src:
                    continue  # comments
                lines.append(f'ERR TRAP {c.rel(f)}:{ln} {tid}: {note}')
    return out_lines(lines, a, 'traps')


def cmd_check(a):
    rc = 0
    a.files = []; a.only = None
    for fn in (cmd_imports, cmd_sig, cmd_assets, cmd_holders, cmd_lang, cmd_traps):
        rc |= fn(a) or 0
    # json validity
    c = Cfg(a.cfg); bad = []
    for r in c.res + c.gen:
        for dp, _, fs in os.walk(r):
            for f in fs:
                if f.endswith(('.json', '.mcmeta')):
                    try: json.load(open(os.path.join(dp, f), encoding='utf8'))
                    except Exception as e: bad.append(f'ERR BAD_JSON {c.rel(os.path.join(dp, f))} {e}')
    rc |= out_lines(bad, a, 'json') or 0
    rc |= cmd_wiring(a) or 0
    # sprite-shift / texture references that point at missing files (tools/texcheck.py, standalone)
    import subprocess
    tc = os.path.join(c.root, 'tools', 'texcheck.py')
    if os.path.exists(tc):
        r = subprocess.run([sys.executable, tc], cwd=c.root, capture_output=True, text=True)
        print('# texcheck: ' + (r.stdout.strip().splitlines() or ['no output'])[-1].replace('# texcheck: ', ''))
        for ln in r.stdout.splitlines():
            if ln.startswith('ERR'): print(ln)
        rc |= 1 if r.returncode else 0
    return rc


SELFTEST_JAVA = '''package modkit_selftest;
import net.minecraft.core.BlockPos;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.entity.ExperienceOrb;
public class Bad extends Block {
	public Bad(Properties p) { super(p); }
	@Override protected InteractionResult useItemOn(ItemStack stack, BlockState state) { return null; }
	@Override protected void noSuchSuperMethod(BlockState s) {}
	@Override void onPlace(BlockState s, Level l, BlockPos p, BlockState o, boolean m) {}
	void f(Level level, Player player, BlockPos pos) {
		level.getBlockState(pos).noSuchMethodZ(1);
		player.noSuchPlayerMethod(null, true);
		new ExperienceOrb(level, 1, 2);
		Direction d = null;
		boolean w = NO_SUCH_CONSTANT;
	}
}
'''


def cmd_selftest(a):
    import tempfile
    c = Cfg(a.cfg)
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, 'modkit_selftest'))
    p = os.path.join(tmp, 'modkit_selftest', 'Bad.java')
    open(p, 'w').write(SELFTEST_JAVA)
    idx = c.index([tmp])
    codes = Counter(r[2] for r in jx.run_check(idx, [os.path.realpath(p)]))
    want = {'OVERRIDE': 2, 'NO_MEMBER': 2, 'CTOR': 1, 'UNRESOLVED': 1, 'OVERRIDE_ACCESS': 1, 'UNRESOLVED_NAME': 1}
    ok = all(codes.get(k, 0) >= v for k, v in want.items())
    print('selftest', 'PASS' if ok else 'FAIL', dict(codes), 'expected >=', want)
    if not ok: print('check lib_sources / neo_patches in modkit.json: the Minecraft and NeoForge sources must be indexed')
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


SHIPPED_LEARNED = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'learned_ports.json')


def load_learned(c):
    """project learned file (its own port) + the tool's shipped learned_ports.json (other finished ports)."""
    import migrate
    ds = [json.load(open(p)) for p in (c.learned_path, SHIPPED_LEARNED) if os.path.exists(p)]
    return migrate.merge_learned(*ds)


def cmd_learn(a):
    """project: ref_java vs java -> modkit_learned.json. --pair OLD NEW (mod checkouts, repeatable): other finished
    ports, filtered to Minecraft / NeoForge names, merged into the shipped tools/modkit/learned_ports.json."""
    import migrate
    c = Cfg(a.cfg)
    if a.pair:
        old = c.old_index()
        names = set()
        for t in old.types.values(): names |= set(t['methods']) | set(t.get('fields', {}) or ())
        names |= {t['simple'] for t in old.types.values()}
        data = migrate.harvest_pairs([tuple(p) for p in a.pair], lib_names=names, min_count=a.min)
        prev = json.load(open(SHIPPED_LEARNED)) if os.path.exists(SHIPPED_LEARNED) and not a.replace else None
        data = migrate.merge_learned(prev, data)
        data['sources'] = sorted(set((prev or {}).get('sources', [])) | {os.path.basename(os.path.normpath(n)) for _, n in a.pair})
        dest = SHIPPED_LEARNED
    else:
        data = migrate.harvest(c.ref_java, c.java)
        dest = c.learned_path
    json.dump(data, open(dest, 'w'), indent=1, sort_keys=True)
    print(f"# learn: {data['pairs']} file pairs -> {len(data['members'])} rename(s), {len(data['classes'])} class move(s), "
          f"{len(data.get('rewrites', {}))} call rewrite(s), {len(data.get('decls', {}))} override change(s) -> {dest}")
    top = sorted(data.get('rewrites', {}).items(), key=lambda kv: -sum(kv[1].values()))[:a.top]
    for o, n in top: print(f'  {o} -> ' + ' | '.join(f'{k} x{v}' for k, v in n.items()))


def cmd_migrate(a):
    import migrate
    c = Cfg(a.cfg)
    new = c.index(extra=c.ref_java)
    old = c.old_index()
    learned = load_learned(c)
    files = []
    for t in a.files:
        if os.path.exists(t): files.append(os.path.abspath(t)); continue
        t2 = t.replace('\\', '/')
        t2 = t2 if t2.endswith('.java') else t2 + '.java'
        hit = [p for p in new.files if p.replace(os.sep, '/').endswith('/' + t2) and any(p.startswith(os.path.realpath(r)) for r in c.ref_java)]
        if not hit: print('  not found:', t)
        files += hit[:1]
    lines, edits = migrate.migrate_files(c, new, old, files, learned)
    print(f'# migrate: {len(lines)} break(s) in {len(files)} file(s)  [score = confidence 0-100]')
    for l in lines[:a.max]: print(l)
    if a.out:
        done = migrate.apply_edits(edits, a.out)
        for d, n in done: print(f'# applied {n} confident rename(s) -> {d}')
    return 0


def cmd_release(a):
    c = Cfg(a.cfg)
    gp = os.path.join(c.root, 'gradle.properties')
    txt = open(gp).read()
    m = re.search(r'^(mod_version\s*=\s*)(\d+)\.(\d+)\.(\d+)', txt, re.M)
    if a.bump and m:
        M, N, P = int(m.group(2)), int(m.group(3)), int(m.group(4))
        new = {'major': (M + 1, 0, 0), 'minor': (M, N + 1, 0), 'patch': (M, N, P + 1)}[a.bump]
        txt = txt[:m.start()] + f'{m.group(1)}{new[0]}.{new[1]}.{new[2]}' + txt[m.end():]
        open(gp, 'w').write(txt); print('mod_version ->', '.'.join(map(str, new)))
    if a.zip:
        skip = {'.git', '.gradle', 'build', 'run', '.modkit_cache', '.idea', 'runs'}
        with zipfile.ZipFile(a.zip, 'w', zipfile.ZIP_DEFLATED) as z:
            for dp, dn, fs in os.walk(c.root):
                dn[:] = [d for d in dn if d not in skip]
                for f in fs:
                    p = os.path.join(dp, f)
                    if os.path.abspath(p) == os.path.abspath(a.zip): continue
                    z.write(p, os.path.relpath(p, c.root))
        print('wrote', a.zip)


# ------------------------------------------------------------------ LLM token savers
def _find_types(idx, name):
    if name in idx.types: return [name]
    name = name.replace('$', '.')
    hits = [f for f, t in idx.types.items() if t['simple'] == name.rpartition('.')[2] and f.endswith(name)]
    return sorted(hits, key=len)[:6]


def cmd_map(a):
    """Permanent old->new API map (tools/modkit/mapdb): what replaced a 1.21.1 member, with confidence + evidence."""
    import mapdb
    db = mapdb.MapDB()
    if not db:
        print('no mapdb data: run `modkit mapdb-build`'); return 1
    for q in a.queries:
        rows = db.query(q)
        if not rows:
            print(f'{q}: not in the map (unchanged, or not a Minecraft/NeoForge member)'); continue
        for r in rows[:a.limit]:
            print(mapdb.fmt(r, top=a.top, min_conf=a.min))
        if len(rows) > a.limit: print(f'... {len(rows) - a.limit} more (--limit)')


def cmd_mapdb_build(a):
    """Rebuild a mapdb file from two sets of compiled jars (seconds; no tokens). Needs java + an ASM jar."""
    here = os.path.dirname(os.path.abspath(__file__))
    asm = a.asm or next(iter(sorted(__import__('glob').glob(os.path.expanduser('~/.gradle/caches/modules-2/files-2.1/org.ow2.asm/asm/*/*/asm-*.jar')))), None)
    if not asm: print('no ASM jar found: pass --asm'); return 1
    java = a.java or 'java'
    tmp = os.path.join(here, 'mapdb', '.work'); os.makedirs(tmp, exist_ok=True)
    dumps = []
    for side, jars in (('old', a.old), ('new', a.new)):
        out = os.path.join(tmp, side + '.tsv.gz')
        subprocess.run([java, '-cp', asm, os.path.join(here, 'mapdb', 'Extract.java'), out] + jars, check=True)
        dumps.append(out)
    dest = os.path.join(here, 'mapdb', f'{a.label.replace("->", "-")}.jsonl.gz')
    subprocess.run([sys.executable, os.path.join(here, 'mapdb', 'build.py'), dumps[0], dumps[1], dest, '--label', a.label], check=True)
    print('wrote', dest)


def cmd_resfix(a):
    """1.21.1 -> 26.1.2 resource fixes in place: recipe ingredients become strings / "#tag", sized fluid tag
    ingredients get the {"ingredient", "amount"} form, renamed tags / items (c:slimeballs, minecraft:chain), loot tables that drop minecraft:air lose that pool, and every item model without an item
    definition gets assets/<ns>/items/<name>.json (26.1 needs one per item). Assets: vanilla texture paths that moved
    (convert/texmoves.json); data/neoforge/loot_modifiers/global_loot_modifiers.json removed (26.1 loads each file);
    neoforge:fluid_container bucket models -> bucket + fluid mask layer with a tint to set."""
    root = os.path.abspath(a.resources)
    changed = made = 0
    data = os.path.join(root, 'data')
    # 26.1.2 renamed / rejected these (both seen in Create's data): c:slimeballs -> c:slime_balls; a loot entry that
    # drops minecraft:air no longer parses ("Item must not be minecraft:air"), so such a table gets no pools
    renamed_tags = {'#c:slimeballs': '#c:slime_balls', 'c:slimeballs': 'c:slime_balls',
                    'minecraft:chain': 'minecraft:iron_chain'}  # 26.1.2 item rename (copper chains added)

    def sized_fluid(o):
        # 1.21.1 sized fluid ingredient {"type": "neoforge:tag", "tag": t, "amount": n} -> 26.1.2's
        # {"ingredient": "#t", "amount": n} (the old form fails: "No key ingredient")
        if isinstance(o, dict) and o.get('type') == 'neoforge:tag' and 'tag' in o and 'amount' in o:
            return {'ingredient': '#' + o['tag'], 'amount': o['amount']}
        if isinstance(o, list): return [sized_fluid(x) for x in o]
        if isinstance(o, dict): return {k: sized_fluid(v) for k, v in o.items()}
        return o
    for dp, _, fs in os.walk(data):
        d = dp.replace(os.sep, '/')
        for fn in fs:
            if not fn.endswith('.json'): continue
            p = os.path.join(dp, fn)
            txt = open(p, encoding='utf8').read()
            new = txt
            for o, n in renamed_tags.items():
                new = new.replace(f'"{o}"', f'"{n}"')
            if '/recipe' in d and '"neoforge:tag"' in new:
                try:
                    j = json.loads(new)
                    k = sized_fluid(j)
                    if k != j: new = json.dumps(k, indent=2) + '\n'
                except Exception: print('  unreadable', p)
            if '/loot_table' in d and '"minecraft:air"' in new:
                try:
                    j = json.loads(new)
                    pools = [q for q in j.get('pools', []) if not all(e.get('name') == 'minecraft:air' for e in q.get('entries', [{}]))]
                    if pools != j.get('pools'):
                        j['pools'] = pools
                        new = json.dumps(j, indent=2) + '\n'
                except Exception: print('  unreadable', p)
            if new != txt:
                changed += 1
                if not a.dry: open(p, 'w', encoding='utf8').write(new)
    for dp, _, fs in os.walk(data):
        if '/recipe' not in dp.replace(os.sep, '/') and '/recipes' not in dp.replace(os.sep, '/'): continue
        for fn in fs:
            if not fn.endswith('.json'): continue
            p = os.path.join(dp, fn)
            try: j = json.load(open(p, encoding='utf8'))
            except Exception: print('  unreadable', p); continue
            k = conv_ingredients(j)
            if k != j:
                changed += 1
                if not a.dry: json.dump(k, open(p, 'w', encoding='utf8'), indent=2)
    assets = os.path.join(root, 'assets')
    for ns in (os.listdir(assets) if os.path.isdir(assets) else []):
        mdir = os.path.join(assets, ns, 'models', 'item')
        if not os.path.isdir(mdir): continue
        for dp, _, fs in os.walk(mdir):
            for fn in fs:
                if not fn.endswith('.json'): continue
                rel = os.path.relpath(os.path.join(dp, fn), mdir)[:-5].replace(os.sep, '/')
                if '/' in rel: continue  # sub-folder models are parts (wrench/gear), never item ids
                dest = os.path.join(assets, ns, 'items', rel + '.json')
                if os.path.exists(dest): continue
                made += 1
                if not a.dry:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    json.dump({'model': {'type': 'minecraft:model', 'model': f'{ns}:item/{rel}'}}, open(dest, 'w'), indent=2)
    # vanilla textures that moved folder in 26.1 (convert/texmoves.json, from the jars: libmoves.build_textures)
    tm = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'convert', 'texmoves.json')
    tex = json.load(open(tm))['moves'] if os.path.exists(tm) else {}
    texfix = 0
    for ns in (os.listdir(assets) if os.path.isdir(assets) else []):
        for dp, _, fs in os.walk(os.path.join(assets, ns)):
            for fn in fs:
                if not fn.endswith('.json'): continue
                p = os.path.join(dp, fn)
                t = open(p, encoding='utf8').read()
                n = re.sub(r'"(minecraft:[a-z0-9_/]+)"', lambda m: '"' + tex.get(m.group(1), m.group(1)) + '"', t)
                if n != t:
                    texfix += 1
                    if not a.dry: open(p, 'w', encoding='utf8').write(n)
    # NeoForge 26.1 loads every file in data/*/loot_modifiers/ as a modifier: the old index file fails to parse
    for dp, _, fs in os.walk(data):
        if 'global_loot_modifiers.json' in fs and dp.replace(os.sep, '/').endswith('neoforge/loot_modifiers'):
            print('  removed', os.path.relpath(os.path.join(dp, 'global_loot_modifiers.json'), root), '(26.1 loads loot_modifiers/*.json directly)')
            changed += 1
            if not a.dry: os.remove(os.path.join(dp, 'global_loot_modifiers.json'))
    # the neoforge:fluid_container bucket model loader is gone: a plain bucket with the fluid mask layer, tinted by the
    # item definition (the tint is a placeholder blue: set the fluid's colour)
    for ns in (os.listdir(assets) if os.path.isdir(assets) else []):
        mdir = os.path.join(assets, ns, 'models', 'item')
        for dp, _, fs in (os.walk(mdir) if os.path.isdir(mdir) else []):
            for fn in fs:
                p = os.path.join(dp, fn)
                if not fn.endswith('.json'): continue
                try: j = json.load(open(p, encoding='utf8'))
                except Exception: continue
                if j.get('loader') != 'neoforge:fluid_container': continue
                rel = os.path.relpath(p, mdir)[:-5].replace(os.sep, '/')
                print(f'  {ns}:item/{rel}: fluid_container -> bucket + mask layer, tint placeholder 0xFF3F76E4 in items/{rel}.json (set the fluid colour)')
                changed += 1
                if not a.dry:
                    json.dump({'parent': 'minecraft:item/generated', 'textures': {'layer0': 'minecraft:item/bucket', 'layer1': 'neoforge:item/mask/bucket_fluid'}},
                              open(p, 'w', encoding='utf8'), indent=2)
                    dest = os.path.join(assets, ns, 'items', rel + '.json')
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    json.dump({'model': {'type': 'minecraft:model', 'model': f'{ns}:item/{rel}',
                                         'tints': [{'type': 'minecraft:constant', 'value': -1}, {'type': 'minecraft:constant', 'value': -12618012}]}},
                              open(dest, 'w', encoding='utf8'), indent=2)
    print(f'{"would change" if a.dry else "changed"} {changed} data files (recipes, renamed tags, air loot, loot modifier index, bucket models), '
          f'{"would add" if a.dry else "added"} {made} item definitions, {texfix} asset files with moved vanilla textures')


def cmd_addon_gap(a):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import addongap
    return addongap.main(a.src)


def cmd_needs(a):
    """Stored per-class API-change data (tools/modkit/portdata): what a mod's class uses that changed in 26.1.2."""
    import glob, gzip
    here = os.path.dirname(os.path.abspath(__file__))
    files = sorted(glob.glob(os.path.join(here, 'portdata', '*.jsonl.gz')))
    if not files: print('no portdata (see MODKIT.md: usage.py)'); return 1
    for q in a.classes:
        ql = q.replace('.', '/').removesuffix('/java')
        hits = []
        for p in files:
            with gzip.open(p, 'rt', encoding='utf8') as f:
                head = json.loads(f.readline())
                for line in f:
                    x = json.loads(line)
                    stem = x['file'][:-5]
                    if stem == ql or stem.endswith('/' + ql) or (a.grep and ql.lower() in stem.lower()):
                        hits.append((head.get('usage', p), x))
        if not hits: print(f'{q}: no changed APIs recorded (unchanged, or not in the indexed mods)'); continue
        for label, x in hits[:a.limit]:
            tag = 'ported' if x['ported'] else 'NOT ported'
            print(f"{x['file']}  [{label}; {tag}; {len(x['changes'])} changed members, {len(x['classes'])} classes]")
            for c in x['classes']:
                print(f"  class {c['old']} -> {c['to'] or 'REDESIGN (no replacement)'}" + (f" ({c['conf']:.2f})" if c['to'] else ''))
            for c in x['changes'][:a.top]:
                to = f"{c['to']} ({c['conf']:.2f}; {c['why']})" if c.get('to') else 'REDESIGN (no replacement)'
                ov = ' [override]' if c.get('override') else ''
                print(f"  {c['uses']}x {c['old']}{ov} [{c['status']}] L{','.join(map(str, c['lines'][:6]))}\n      -> {to}")
            if len(x['changes']) > a.top: print(f"  ... {len(x['changes']) - a.top} more (--top)")


def xform_tree_files(paths):
    """Apply the built-in RULES + repo modkit_rules.json to .java files, as convert does: PORT notes are set aside
    and dropped where a rule changed the line. Returns how many files changed."""
    here = os.path.dirname(os.path.abspath(__file__))
    rules = list(RULES)
    rp = os.path.join(here, '..', '..', 'modkit_rules.json')
    if os.path.exists(rp):
        for r in json.load(open(rp)): rules.append((r['id'], r['regex'], r.get('repl'), r.get('note', '')))
    n = 0
    for p in paths:
        if not p.endswith('.java'): continue
        txt = open(p, encoding='utf8').read()
        lines = txt.split('\n')
        notes = {}
        for i, l in enumerate(lines):
            k = l.find('  // PORT')
            if k >= 0: notes[i] = l[k:]; lines[i] = l[:k]
        code = '\n'.join(lines)
        new, flags, applied = xform_text(code, rules)
        nl = new.split('\n')
        if len(nl) == len(lines):
            nl = [l + (notes[i] if i in notes and l == lines[i] else '') for i, l in enumerate(nl)]
        new = '\n'.join(nl)
        if new != txt: open(p, 'w', encoding='utf8').write(new); n += 1
    return n


def cmd_draft(a):
    """Extract `modkit convert` drafts of unported classes from tools/modkit/portdata/*-drafts.tar.gz."""
    import glob, tarfile
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.abspath(a.out)
    n = 0
    got = []
    for p in sorted(glob.glob(os.path.join(here, 'portdata', '*-drafts.tar.gz'))):
        with tarfile.open(p) as t:
            names = t.getnames()
            for q in a.classes:
                ql = q.replace('.', '/').removesuffix('/java')
                for m in names:
                    if not m.endswith('.java'): continue
                    stem = m[:-5].removeprefix('./')
                    if stem == ql or stem.endswith('/' + ql) or (a.grep and ql.lower() in stem.lower()):
                        t.extract(m, out, filter='data'); n += 1
                        got.append(os.path.join(out, m.removeprefix('./')))
                        print('draft:', got[-1])
            if a.report:
                t.extract('./PORT_REPORT.md' if './PORT_REPORT.md' in names else 'PORT_REPORT.md', out, filter='data')
    if not n: print('no draft (already ported, or no such class)')
    elif not a.no_xform:
        # the tarball was converted with the rules of its day: apply today's (fixes learned since then)
        print(f'xform rules (current) changed {xform_tree_files(got)} of {len(got)} drafts')


def cmd_convert(a):
    """Old-version source tree -> converted temp tree (+ PORT_REPORT.md) using exact javac resolution + the mapdb."""
    here = os.path.dirname(os.path.abspath(__file__))
    cp = a.cp
    if cp.startswith('@'): cp = open(cp[1:]).read().strip()
    java = a.java or 'java'
    src = os.path.abspath(a.src); out = os.path.abspath(a.out)
    if os.path.exists(out) and os.listdir(out) and not a.force:
        print(f'{out} is not empty (--force to overwrite)'); return 1
    if os.path.exists(out): shutil.rmtree(out)
    refs = os.path.join(out + '.refs.jsonl')
    subprocess.run([java, os.path.join(here, 'convert', 'Resolve.java'), refs, cp, src], check=True)
    subprocess.run([sys.executable, os.path.join(here, 'convert', 'convert.py'), refs, src, out, '--min', str(a.min)], check=True)
    if not a.no_xform:
        n = xform_tree_files([os.path.join(dp, fn) for dp, _, fs in os.walk(out) for fn in fs])
        print(f'xform rules changed {n} files')
    os.remove(refs)
    print(f'converted tree: {out}  (finish: grep -rn "// PORT" {out}; report {os.path.join(out, "PORT_REPORT.md")})')


def cmd_oldcp(a):
    """Compile classpath of a Gradle (ModDevGradle) project, e.g. the mod's old-version branch, for `convert --cp`."""
    proj = os.path.abspath(a.project)
    env = dict(os.environ)
    if a.java_home: env['JAVA_HOME'] = a.java_home
    gw = os.path.join(proj, 'gradlew')
    init = os.path.join(proj, '.modkit_cp.gradle')
    open(init, 'w').write("allprojects { afterEvaluate { p -> if (p.hasProperty('sourceSets')) p.tasks.register('modkitPrintCp') "
                          "{ doLast { println 'MODKIT_CP=' + p.sourceSets.main.compileClasspath.asPath } } } }\n")
    try:
        if not a.skip_artifacts:  # the patched Minecraft jar on the classpath only exists after this
            subprocess.run([gw, 'createMinecraftArtifacts', '--no-daemon', '-q'], cwd=proj, env=env, check=False)
        # --no-configuration-cache: the init-script task reads the classpath at execution time (projects with the cache on fail)
        r = subprocess.run([gw, '-I', init, 'modkitPrintCp', '--no-daemon', '-q', '--no-configuration-cache'], cwd=proj, env=env, capture_output=True, text=True)
    finally:
        os.remove(init)
    cp = next((l[len('MODKIT_CP='):] for l in r.stdout.splitlines() if l.startswith('MODKIT_CP=')), None)
    if not cp:
        print(r.stdout[-2000:], r.stderr[-2000:]); print('no classpath (wrong JAVA_HOME for this Gradle? pass --java-home)'); return 1
    missing = [p for p in cp.split(os.pathsep) if not os.path.exists(p)]
    open(a.out, 'w').write(cp)
    print(f'wrote {a.out}: {len(cp.split(os.pathsep))} entries' + (f', {len(missing)} missing (run createMinecraftArtifacts)' if missing else ''))


def tidy_imports_text(text):
    """Dedupe imports, drop non-static ones whose simple name the code no longer uses, and group them the port's way:
    static | java/javax | org | com | the rest (io, net, ...), sorted, one blank line between groups. Comments and
    string literals are ignored when looking for uses (a name only in a javadoc {@link} counts as used)."""
    m = list(re.finditer(r'^import\s+(static\s+)?([\w.]+(?:\.\*)?);[^\n]*\n', text, re.M))
    if not m: return text, []
    start, end = m[0].start(), m[-1].end()
    head, block, tail = text[:start], text[start:end], text[end:]
    if re.search(r'^(?!import\b|\s*$|\s*//).+$', block, re.M):
        return text, ['skipped: code between imports']
    body = re.sub(r'"(?:\\.|[^"\\])*"', '""', tail)
    links = ' '.join(re.findall(r'\{@(?:link|linkplain|code)\s+([\w.#]+)', body))
    body = re.sub(r'/\*.*?\*/|//[^\n]*', ' ', body, flags=re.S) + ' ' + links
    seen, keep, dropped = set(), [], []
    for x in m:
        static, name = bool(x.group(1)), x.group(2)
        key = (static, name)
        if key in seen: dropped.append(name.rpartition('.')[2] + ' (dup)'); continue
        seen.add(key)
        simple = name.rpartition('.')[2]
        if not static and simple != '*' and not re.search(r'(?<![\w$])' + re.escape(simple) + r'\b', body):
            dropped.append(simple); continue
        keep.append(key)
    def group(k):
        st, n = k
        if st: return 0
        if n.startswith(('java.', 'javax.')): return 1
        if n.startswith('org.'): return 2
        if n.startswith('com.'): return 3
        return 4
    out, last = [], None
    for k in sorted(keep, key=lambda k: (group(k), k[1])):
        g = group(k)
        if last is not None and g != last: out.append('')
        out.append(f'import {"static " if k[0] else ""}{k[1]};')
        last = g
    new = head + '\n'.join(out) + '\n' + tail
    return new, ([f'dropped {", ".join(dropped)}'] if dropped else [])


def add_imports_text(text, names):
    """Insert imports at their sorted place inside the matching group (static | java/javax | org | com | rest), leaving
    every other line as it is (no churn in shared files). Already-present imports are skipped."""
    def grp(n):
        if n.startswith(('java.', 'javax.')): return 1
        if n.startswith('org.'): return 2
        if n.startswith('com.'): return 3
        return 4
    lines = text.split('\n')
    have = {l[7:-1] for l in lines if l.startswith('import ') and not l.startswith('import static')}
    added = []
    for name in names:
        if name in have: continue
        idx = last = None
        for i, l in enumerate(lines):
            if l.startswith('import ') and not l.startswith('import static'):
                n = l[7:-1]
                if grp(n) == grp(name):
                    last = i
                    if n > name and idx is None: idx = i
        if idx is None and last is not None: idx = last + 1
        if idx is not None:
            lines.insert(idx, f'import {name};')
        else:
            later = [i for i, l in enumerate(lines) if l.startswith('import ') and not l.startswith('import static')
                     and grp(l[7:-1]) > grp(name)]
            if later: lines[later[0]:later[0]] = [f'import {name};', '']
            else:
                pk = next(i for i, l in enumerate(lines) if l.startswith('package '))
                lines[pk + 1:pk + 1] = ['', f'import {name};']
        have.add(name); added.append(name.rpartition('.')[2])
    return '\n'.join(lines), added


def cmd_add_import(a):
    """add imports to one file without re-sorting the rest (see add_imports_text)."""
    t = open(a.file, encoding='utf8').read()
    n, added = add_imports_text(t, a.names)
    if n != t and not a.dry: open(a.file, 'w', encoding='utf8').write(n)
    print(f'{a.file}: ' + (f'added {", ".join(added)}' if added else 'nothing to add'))


def cmd_tidy_imports(a):
    """tidy the imports of hand-edited files (see tidy_imports_text)."""
    for f in a.files:
        t = open(f, encoding='utf8').read()
        n, notes = tidy_imports_text(t)
        if n != t and not a.dry: open(f, 'w', encoding='utf8').write(n)
        print(f'{f}: {"changed" if n != t else "ok"}' + (f' ({"; ".join(notes)})' if notes else ''))


def _javac25():
    """javac for 26.1.2 class files (Java 25). A default `javac` older than 25 cannot read the Minecraft jar and
    reports thousands of bogus 'cannot find symbol' errors, so fall back to Gradle's provisioned JDK 25."""
    import glob, shutil
    j = shutil.which('javac')
    if j:
        v = subprocess.run([j, '-version'], capture_output=True, text=True)
        m = re.search(r'javac (\d+)', v.stdout + v.stderr)
        if m and int(m.group(1)) >= 25: return j
    for home in sorted(glob.glob(os.path.expanduser('~/.gradle/jdks/*25*')) + glob.glob('/usr/lib/jvm/*25*')):
        if os.path.exists(os.path.join(home, 'bin', 'javac')):
            print(f'# errcount: using {home}/bin/javac (default javac is older than 25)')
            return os.path.join(home, 'bin', 'javac')
    print('# errcount: WARNING no JDK 25 javac found; results will be bogus (pass --javac)')
    return j or 'javac'


def cmd_errcount(a):
    """javac a source tree against a classpath: total errors + what kinds (measures a conversion; nothing is kept)."""
    import tempfile
    cp = a.cp[1:] if a.cp.startswith('@') else None
    cp = open(cp).read().strip() if cp else a.cp
    files = [os.path.join(d, f) for d, _, fs in os.walk(a.src) for f in fs if f.endswith('.java')]
    with tempfile.TemporaryDirectory() as tmp:
        lst = os.path.join(tmp, 'files.txt'); open(lst, 'w').write('\n'.join(files))
        r = subprocess.run([a.javac or _javac25(), '-proc:none', '-nowarn', '-Xmaxerrs', '100000', '-d', os.path.join(tmp, 'out'),
                            '-cp', cp, '@' + lst], capture_output=True, text=True)
    log = r.stderr + r.stdout
    errs = re.findall(r'^(.*?\.java):\d+: error: (.*)$', log, re.M)
    print(f'{len(errs)} errors in {len({e[0] for e in errs})} of {len(files)} files')
    if getattr(a, 'by_file', False):
        for f, n in Counter(e[0] for e in errs).most_common():
            print(f'  {n:5}  {os.path.relpath(f, a.src) if f.startswith(a.src) else f}')
    kinds = Counter(re.sub(r' for .*|\(.*', '', m) for _, m in errs)
    for k, n in kinds.most_common(a.top): print(f'  {n:5}  {k}')
    syms = Counter(re.findall(r'symbol:\s+(.*)', log))
    if syms:
        print('  missing symbols:')
        for k, n in syms.most_common(a.top): print(f'  {n:5}  {k}')
    if a.log: open(a.log, 'w').write(log)


def cmd_xfer(a):
    """Legacy IItemHandler / IFluidHandler / IEnergyStorage code -> transfer API (types, then the calls javac reports)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'convert'))
    import xfer
    cp = open(a.cp[1:]).read().strip() if a.cp.startswith('@') else a.cp
    typed = xfer.types_pass(a.src, a.helper)
    print(f'types: {len(typed)} files')
    n, nf = xfer.calls_pass(a.src, cp, a.helper, a.javac or _javac25())
    print(f'calls: {n} rewritten in {nf} files (helper {a.helper}; copy tools/modkit/shims/Slots.java there first)')


def cmd_api(a):
    """Compact member list of a Minecraft / NeoForge / project type (instead of opening a 3000-line source file)."""
    c = Cfg(a.cfg); idx = c.index()
    def mk(p): return re.compile(re.sub(r'\\?\(\)?$', '', p) + ('$' if p.endswith('(') or p.endswith('\\(') else ''), re.I) if p else None
    queries = []
    for name in a.types:
        # Type.member (member lower-case) -> exact member, inherited, only types that have it
        head, _, mem = name.rpartition('.')
        if head and mem[:1].islower() and _find_types(idx, head):
            queries.append((head, re.compile('^' + re.escape(mem) + '$'), True))
        else:
            queries.append((name, mk(a.grep), False))
    for name, rx, member_q in queries:
        fqns = _find_types(idx, name)
        if not fqns: print(f'? {name}: not indexed'); continue
        for fqn in fqns:
            t = idx.types[fqn]
            order = idx.hierarchy(fqn)[0] if (a.inherited or member_q) else [fqn]
            if member_q and not any(rx.search(nm) for o in order if o in idx.types for nm in idx.types[o]['methods']) \
                    and not any(rx.search(f) for o in order if o in idx.types for f in (idx.types[o].get('fields') or {})):
                continue
            ext = ', '.join(t['ext']); imp = ', '.join(t['impl'])
            print(f"# {t['kind']} {fqn}{' extends ' + ext if ext else ''}{' implements ' + imp if imp else ''}  ({c.rel(t['file'])}:{t['line']})")
            if not a.no_ctors:
                for ps, va in t['ctors']:
                    sig = f"new {t['simple']}({', '.join(ps)}{'...' if va else ''})"
                    if not rx or rx.search(sig): print('  ' + sig)
            for owner in order:
                ot = idx.types.get(owner)
                if ot is None: continue
                tag = '' if owner == fqn else f"  [{ot['simple']}]"
                for nm in sorted(ot['methods']):
                    if rx and not rx.search(nm): continue
                    for m in ot['methods'][nm]:
                        tp = ('<' + ','.join(m.get('tp') or []) + '> ') if m.get('tp') else ''
                        vis = m.get('vis')
                        vis = '' if vis in (None, 'public') else vis + ' '
                        print(f"  {vis}{'static ' if m['st'] else ''}{tp}{m['ret']} {nm}({', '.join(m['p'])}{'...' if m['va'] else ''}) :{m['line']}{tag}")
                if a.fields:
                    for fn, f in sorted(ot['fields'].items()):
                        if rx and not rx.search(fn): continue
                        print(f"  {'static ' if f['st'] else ''}{f['t']} {fn}{tag}")
            pat = idx.patched.get(fqn)
            if pat:
                names = sorted(n for n in pat if not rx or rx.search(n))
                if names: print('  + NeoForge-patched members (bodies not indexed): ' + ', '.join(names[:40]))
    return 0


def cmd_install(a):
    """Merge a staged resource tree (made with port-assets/port-data --out) into the project: copies files that don't
    exist yet, merges lang/en_us.json keys, reports conflicts, optionally deletes the staging dir."""
    c = Cfg(a.cfg); src = os.path.abspath(a.dir); dst = c.res[0]
    if os.path.isdir(os.path.join(src, 'src', 'main', 'resources')): src = os.path.join(src, 'src', 'main', 'resources')
    n = conflicts = 0; langs = 0
    for dp, _, fs in os.walk(src):
        for f in fs:
            sp = os.path.join(dp, f); rel = os.path.relpath(sp, src); tp = os.path.join(dst, rel)
            if rel.replace(os.sep, '/').endswith('/sounds.json'):
                cur = json.load(open(tp)) if os.path.exists(tp) else {}
                langs += append_json_keys(tp, {k: v for k, v in json.load(open(sp)).items() if k not in cur}, compact=True)
                continue
            if rel.replace(os.sep, '/').endswith('lang/en_us.json'):
                cur = json.load(open(tp)) if os.path.exists(tp) else {}
                add = {k: v for k, v in json.load(open(sp)).items() if k not in cur}
                cur.update(add); langs += len(add)
                os.makedirs(os.path.dirname(tp), exist_ok=True)
                open(tp, 'w').write(json.dumps(cur, indent=2, ensure_ascii=False) + '\n'); continue
            if os.path.exists(tp):
                same = open(sp, 'rb').read() == open(tp, 'rb').read()
                if not same: print('CONFLICT', rel); conflicts += 1
                continue
            os.makedirs(os.path.dirname(tp), exist_ok=True); shutil.copy(sp, tp); n += 1
    print(f'# install: {n} file(s) copied, {langs} lang / sounds.json key(s), {conflicts} conflict(s) (kept the project file)')
    if a.rm and not conflicts: shutil.rmtree(os.path.abspath(a.dir)); print('# removed', a.dir)
    return 1 if conflicts else 0


def cmd_brief(a):
    """Project snapshot for an LLM starting cold: version, registry counts, recipe types, git head, changelog titles,
    and (with ref_resources) how many reference blocks / items are still missing."""
    c = Cfg(a.cfg)
    gp = os.path.join(c.root, 'gradle.properties')
    props = dict(re.findall(r'^(\w+)\s*=\s*(.*)$', open(gp).read(), re.M)) if os.path.exists(gp) else {}
    print('# ' + ' '.join(f'{k}={props[k]}' for k in ('mod_version', 'minecraft_version', 'neo_version') if k in props))
    reg, full = scan_registry(c)
    print(f"registered: blocks={len(reg['block'])} items={len(reg['item'])} block_entities={len(reg['be'])}")
    types = set()
    for r in c.res:
        d = os.path.join(r, 'data', c.namespace, 'recipe')
        if os.path.isdir(d):
            for dp, _, fs in os.walk(d):
                for f in fs:
                    if f.endswith('.json'):
                        try: types.add(json.load(open(os.path.join(dp, f))).get('type', '?'))
                        except Exception: pass
    print('recipe types in data: ' + ', '.join(sorted(types)))
    if c.ref_res:
        ref_b, ref_i = set(), set()
        for r in c.ref_res:
            bs = os.path.join(r, 'assets', c.ref_ns, 'blockstates')
            if os.path.isdir(bs): ref_b |= {f[:-5] for f in os.listdir(bs) if f.endswith('.json')}
            it = os.path.join(r, 'assets', c.ref_ns, 'models', 'item')
            if os.path.isdir(it): ref_i |= {f[:-5] for f in os.listdir(it) if f.endswith('.json')}
        mb = sorted(ref_b - set(reg['block'])); mi = sorted(ref_i - set(reg['item']) - ref_b)
        print(f'reference blocks not registered: {len(mb)} / {len(ref_b)}; items (non-block): {len(mi)}')
        if a.missing:
            print('  blocks: ' + ' '.join(mb)); print('  items: ' + ' '.join(mi))
    try:
        log = subprocess.run(['git', '-C', c.root, 'log', '--oneline', '-n', str(a.commits)], capture_output=True, text=True).stdout
        print('git:\n' + ''.join('  ' + l + '\n' for l in log.splitlines()), end='')
    except Exception: pass
    cl = os.path.join(c.root, 'CHANGELOG.md')
    if os.path.exists(cl):
        heads = re.findall(r'^## (.+)$', open(cl).read(), re.M)[:a.entries]
        print('changelog: ' + ' | '.join(heads))
    return 0


def _strip_java(text):
    out = []
    in_c = False
    for line in text.splitlines():
        st = line.strip()
        if in_c:
            if '*/' in st: in_c = False
            continue
        if st.startswith('/*'):
            if '*/' not in st: in_c = True
            continue
        if not st or st.startswith('//') or st.startswith('import ') or st.startswith('package '): continue
        out.append(re.sub(r'\s+', ' ', st))
    return out


def cmd_refdiff(a):
    """Diff of a ported file against the reference class with the same package path, ignoring imports, comments and
    whitespace: shows only what the port changed (review aid; much smaller than reading both files)."""
    c = Cfg(a.cfg)
    for f in a.files:
        fp = os.path.abspath(f)
        rel = None
        for r in c.java:
            if fp.startswith(r + os.sep): rel = os.path.relpath(fp, r)
        ref = jfind(c.ref_java, '', rel) if rel else None
        if not ref: print(f'? {f}: no reference file at the same path'); continue
        import difflib
        A, B = _strip_java(open(ref).read()), _strip_java(open(fp).read())
        d = list(difflib.unified_diff(A, B, 'ref', 'port', n=a.context, lineterm=''))
        same = sum(1 for x in difflib.SequenceMatcher(None, A, B).get_matching_blocks() for _ in range(x.size))
        print(f'# {rel}: ref {len(A)} / port {len(B)} code lines, {same} identical')
        for line in d[2:]: print(line)
    return 0


# ------------------------------------------------------------------ Create-Fly reference (Catnip / Ponder / Flywheel on 26.1)
FLY_PKG = [  # Fly package -> original package (Fly splits client code into ...client...)
    ('com.zurrtum.create.client.catnip', 'net.createmod.catnip'), ('com.zurrtum.create.catnip', 'net.createmod.catnip'),
    ('com.zurrtum.create.client.ponder', 'net.createmod.ponder'), ('com.zurrtum.create.ponder', 'net.createmod.ponder'),
    ('com.zurrtum.create.client.flywheel', 'dev.engine_room.flywheel'),
    ('com.zurrtum.create.client', 'com.simibubi.create'), ('com.zurrtum.create', 'com.simibubi.create'),
]


def _fly_files(c):
    if not c.fly or not os.path.isdir(c.fly):
        sys.exit(f'Create-Fly not found at {c.fly or "(fly_root unset)"}: run bash tools/fly/fetch.sh')
    out = []
    for sub in ('src/main/java', 'src/client/java'):
        root = os.path.join(c.fly, sub)
        for dp, _, fs in os.walk(root):
            for f in fs:
                if f.endswith('.java'): out.append((root, os.path.join(dp, f)))
    return out


def _fly_orig(fqn):
    for a, b in FLY_PKG:
        if fqn == a or fqn.startswith(a + '.'): return b + fqn[len(a):]
    return fqn


def cmd_fly(a):
    """Find code in the pinned Create-Fly snapshot (Fabric, MC 26.1.2; Catnip, Ponder, Flywheel and Create already on
    26.1 rendering). Lists matches with their original package; --show prints one file; --copy DIR writes it with
    packages mapped back to the originals (net.createmod.catnip / ponder, dev.engine_room.flywheel,
    com.simibubi.create) as a starting point. Fabric-only calls (net.fabricmc, Fabric mixins, FabricBlockStateModel)
    are listed for replacement with NeoForge equivalents."""
    c = Cfg(a.cfg)
    rx = re.compile(a.pattern, re.I)
    hits = []
    for root, fp in _fly_files(c):
        rel = os.path.relpath(fp, root)
        fqn = rel[:-5].replace(os.sep, '.')
        if rx.search(fqn) or rx.search(os.path.basename(fp)[:-5]):
            hits.append((fqn, fp))
    hits.sort(key=lambda h: (len(h[0]), h[0]))
    if not hits: print('no match'); return 1
    if a.show or a.copy:
        fqn, fp = hits[0]
        text = open(fp, encoding='utf-8', errors='replace').read()
        mapped = text
        for x, y in FLY_PKG: mapped = mapped.replace(x + '.', y + '.').replace('package ' + x + ';', 'package ' + y + ';')
        fab = sorted(set(re.findall(r'^import (net\.fabricmc[\w.]*);', text, re.M)))
        print(f'# {_fly_orig(fqn)}  (Fly: {c.rel(fp) if fp.startswith(c.root) else fp}, {text.count(chr(10))} lines)')
        if fab: print('# Fabric imports to replace: ' + ', '.join(fab))
        if a.copy:
            dest = os.path.join(a.copy, *_fly_orig(fqn).split('.')) + '.java'
            os.makedirs(os.path.dirname(dest), exist_ok=True); open(dest, 'w').write(mapped)
            print('# wrote', dest)
        else:
            print(mapped)
        return 0
    lim = a.max or 40
    for fqn, fp in hits[:lim]:
        n = sum(1 for _ in open(fp, encoding='utf-8', errors='replace'))
        print(f'{n:5d}  {_fly_orig(fqn)}' + ('' if _fly_orig(fqn) == fqn else f'   [fly: {fqn}]'))
    if len(hits) > lim: print(f'... {len(hits) - lim} more (--max)')
    return 0


def main():
    ap = argparse.ArgumentParser(prog='modkit')
    com = argparse.ArgumentParser(add_help=False)
    com.add_argument('--cfg'); com.add_argument('--max', type=int, default=150)
    sp = ap.add_subparsers(dest='cmd', required=True)
    p = sp.add_parser('init', parents=[com]); p.add_argument('dir', nargs='?', default='.'); p.set_defaults(f=cmd_init)
    p = sp.add_parser('sig', parents=[com]); p.add_argument('files', nargs='*'); p.add_argument('--only'); p.set_defaults(f=cmd_sig)
    p = sp.add_parser('imports', parents=[com]); p.add_argument('files', nargs='*'); p.set_defaults(f=cmd_imports)
    p = sp.add_parser('assets', parents=[com]); p.set_defaults(f=cmd_assets)
    p = sp.add_parser('check', parents=[com]); p.set_defaults(f=cmd_check)
    p = sp.add_parser('port-data', parents=[com]); p.add_argument('--kinds', default='recipe'); p.add_argument('--out', help='stage into this resource root instead of the project'); p.add_argument('--glob'); p.add_argument('--copy', action='store_true')
    p.add_argument('--convert', action='store_true'); p.add_argument('--force', action='store_true'); p.add_argument('--top', type=int, default=25)
    p.add_argument('--assume', nargs='*', help='ref item names to treat as available (regex ok)')
    p.add_argument('--optional-missing', action='store_true', help='tags: write unported entries as required:false instead of blocking the file')
    p.set_defaults(f=cmd_port_data)
    p = sp.add_parser('port-assets', parents=[com]); p.add_argument('names', nargs='*'); p.add_argument('--sound', nargs='+', help='sound event ids (sounds.json entry, .ogg files, subtitle)'); p.add_argument('--particle', nargs='+', help='particle ids (particles/<id>.json + sprites)'); p.add_argument('--out', help='stage into this resource root instead of the project'); p.add_argument('--force', action='store_true'); p.add_argument('--loot', action='store_true'); p.set_defaults(f=cmd_port_assets)
    p = sp.add_parser('scope', parents=[com]); p.add_argument('targets', nargs='+'); p.add_argument('--all', action='store_true'); p.add_argument('--depth', type=int, default=2); p.add_argument('--ignore', help='regex of ref classes to skip (advancement|contraption...)'); p.set_defaults(f=cmd_scope)
    p = sp.add_parser('xform', parents=[com]); p.add_argument('files', nargs='+'); p.add_argument('--out'); p.add_argument('--inplace', action='store_true'); p.set_defaults(f=cmd_xform)
    p = sp.add_parser('learn', parents=[com]); p.add_argument('--top', type=int, default=25)
    p.add_argument('--pair', nargs=2, action='append', metavar=('OLD', 'NEW'), help='finished port: old and new mod checkout (repeatable)')
    p.add_argument('--min', type=int, default=1, help='min occurrences kept (with --pair)'); p.add_argument('--replace', action='store_true', help='rebuild learned_ports.json instead of merging')
    p.set_defaults(f=cmd_learn)
    p = sp.add_parser('port', parents=[com], help='migrate+xform+imports -> drafts in place + one fix list'); p.add_argument('files', nargs='+')
    p.add_argument('--into', help='java root for drafts (default: first project java root)'); p.add_argument('--force', action='store_true')
    p.add_argument('--width', type=int, default=220); p.set_defaults(f=cmd_port)
    p = sp.add_parser('migrate', parents=[com]); p.add_argument('files', nargs='+'); p.add_argument('--out', help='write copies with confident renames applied'); p.set_defaults(f=cmd_migrate)
    p = sp.add_parser('draft', parents=[com], help='extract stored convert drafts of unported classes'); p.add_argument('classes', nargs='+'); p.add_argument('--no-xform', action='store_true', help='keep the stored draft as converted (skip today\'s xform rules)'); p.add_argument('--out', default='/tmp/drafts'); p.add_argument('--grep', action='store_true'); p.add_argument('--report', action='store_true'); p.set_defaults(f=cmd_draft)
    p = sp.add_parser('addon-gap', parents=[com], help='Create/Catnip/Flywheel/Ponder classes an addon imports that the port lacks'); p.add_argument('src'); p.set_defaults(f=cmd_addon_gap)
    p = sp.add_parser('needs', parents=[com], help='stored API-change list for a class of an indexed mod (Create...)'); p.add_argument('classes', nargs='+'); p.add_argument('--top', type=int, default=40); p.add_argument('--limit', type=int, default=5); p.add_argument('--grep', action='store_true'); p.set_defaults(f=cmd_needs)
    p = sp.add_parser('resfix', parents=[com], help='26.1 resource fixes: recipe ingredients, item definitions'); p.add_argument('resources'); p.add_argument('--dry', action='store_true'); p.set_defaults(f=cmd_resfix)
    p = sp.add_parser('oldcp', parents=[com], help='compile classpath of a Gradle project (for convert --cp)'); p.add_argument('project'); p.add_argument('--out', required=True); p.add_argument('--java-home'); p.add_argument('--skip-artifacts', action='store_true'); p.set_defaults(f=cmd_oldcp)
    p = sp.add_parser('add-import', parents=[com], help='insert imports at their sorted place, nothing else moves'); p.add_argument('file'); p.add_argument('names', nargs='+'); p.add_argument('--dry', action='store_true'); p.set_defaults(f=cmd_add_import)
    p = sp.add_parser('tidy-imports', parents=[com], help='dedupe / drop unused / group imports of edited files'); p.add_argument('files', nargs='+'); p.add_argument('--dry', action='store_true'); p.set_defaults(f=cmd_tidy_imports)
    p = sp.add_parser('xfer', parents=[com], help='legacy item/fluid/energy handlers -> transfer API, in place (types, then reported calls)'); p.add_argument('src'); p.add_argument('--cp', required=True); p.add_argument('--helper', required=True, help='fully qualified Slots shim class, e.g. com.example.mod.util.Slots'); p.add_argument('--javac'); p.set_defaults(f=cmd_xfer)
    p = sp.add_parser('errcount', parents=[com], help='javac a tree against a classpath: error count + kinds'); p.add_argument('src'); p.add_argument('--cp', required=True); p.add_argument('--top', type=int, default=15); p.add_argument('--javac'); p.add_argument('--log'); p.add_argument('--by-file', action='store_true', help='error count per file'); p.set_defaults(f=cmd_errcount)
    p = sp.add_parser('convert', parents=[com], help='old-version source tree -> converted temp tree + PORT_REPORT.md'); p.add_argument('src'); p.add_argument('--out', required=True); p.add_argument('--cp', required=True, help='old compile classpath (string or @file)'); p.add_argument('--min', type=float, default=0.75); p.add_argument('--no-xform', action='store_true'); p.add_argument('--java'); p.add_argument('--force', action='store_true'); p.set_defaults(f=cmd_convert)
    p = sp.add_parser('map', parents=[com], help='what replaced an old API member (permanent mapdb)'); p.add_argument('queries', nargs='+'); p.add_argument('--top', type=int, default=3); p.add_argument('--min', type=float, default=0.0); p.add_argument('--limit', type=int, default=6); p.set_defaults(f=cmd_map)
    p = sp.add_parser('mapdb-build', parents=[com], help='rebuild the API map from old/new jars'); p.add_argument('--old', nargs='+', required=True); p.add_argument('--new', nargs='+', required=True); p.add_argument('--label', required=True, help='e.g. 1.21.1->26.1.2'); p.add_argument('--asm'); p.add_argument('--java'); p.set_defaults(f=cmd_mapdb_build)
    p = sp.add_parser('api', parents=[com], help='member signatures of a type'); p.add_argument('types', nargs='+'); p.add_argument('--grep'); p.add_argument('--inherited', action='store_true'); p.add_argument('--fields', action='store_true'); p.add_argument('--no-ctors', action='store_true'); p.set_defaults(f=cmd_api)
    p = sp.add_parser('install', parents=[com], help='merge a staged resource tree'); p.add_argument('dir'); p.add_argument('--rm', action='store_true'); p.set_defaults(f=cmd_install)
    p = sp.add_parser('brief', parents=[com], help='project snapshot for an LLM'); p.add_argument('--missing', action='store_true'); p.add_argument('--commits', type=int, default=8); p.add_argument('--entries', type=int, default=8); p.set_defaults(f=cmd_brief)
    p = sp.add_parser('refdiff', parents=[com], help='port vs reference diff, code only'); p.add_argument('files', nargs='+'); p.add_argument('--context', type=int, default=1); p.set_defaults(f=cmd_refdiff)
    p = sp.add_parser('fly', parents=[com], help='find / show / copy code from the pinned Create-Fly snapshot'); p.add_argument('pattern'); p.add_argument('--show', action='store_true'); p.add_argument('--copy'); p.set_defaults(f=cmd_fly)
    p = sp.add_parser('register', parents=[com], help='registry wiring from Create\'s Registrate entries (missing refs + given blocks)')
    p.add_argument('ids', nargs='*', help='block ids / AllBlocks field names to add even if unreferenced')
    p.add_argument('--apply', action='store_true'); p.add_argument('--tag', help='comment tag, e.g. M3')
    p.add_argument('--verbose', '-v', action='store_true'); p.set_defaults(f=cmd_register)
    p = sp.add_parser('task', parents=[com], help='run a hand-off job: install, port, register, lang, check')
    p.add_argument('id'); p.add_argument('--dry', action='store_true'); p.add_argument('--force', action='store_true')
    p.add_argument('--skip', help='regex of classes not to port'); p.add_argument('--deps', help='regex of dependency (d1+) classes to port too')
    p.set_defaults(f=cmd_task)
    p = sp.add_parser('wiring', parents=[com], help='recipe sync / JEI coverage, client tickers'); p.set_defaults(f=cmd_wiring)
    p = sp.add_parser('traps', parents=[com], help='known compile-but-wrong patterns (modkit_rules.json entries with "check": true)'); p.add_argument('files', nargs='*'); p.set_defaults(f=cmd_traps)
    p = sp.add_parser('selftest', parents=[com]); p.set_defaults(f=cmd_selftest)
    p = sp.add_parser('env', parents=[com], help='link the kit env.sh (writes .modkit_env.sh) / show MODKIT_* paths'); p.add_argument('path', nargs='?'); p.set_defaults(f=cmd_env)
    p = sp.add_parser('lang', parents=[com], help='lang keys used in code but missing from en_us.json'); p.add_argument('--copy', action='store_true', help='add the missing keys the reference has'); p.add_argument('--into', help='with --copy: lang file to add them to (a staged job\'s port/.../en_us.json); default the project\'s'); p.set_defaults(f=cmd_lang)
    p = sp.add_parser('release', parents=[com]); p.add_argument('--bump', choices=['major', 'minor', 'patch']); p.add_argument('--zip'); p.set_defaults(f=cmd_release)
    a = ap.parse_args()
    sys.exit(a.f(a) or 0)


if __name__ == '__main__':
    main()
