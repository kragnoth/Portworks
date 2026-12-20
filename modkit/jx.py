"""jx: Java source indexer + static signature checker (tree-sitter). No JDK needed.

Indexes declarations of any number of source roots (Minecraft, NeoForge, the mod), then checks the mod's files:
  OVERRIDE   @Override method matches nothing in its supertypes (wrong name / arity / param types)
  NO_MEMBER  X.m() / x.m() / X.FIELD where X's type is known and the member does not exist
  ARITY      method exists but not with this argument count
  CTOR       new X(args) with an argument count X has no constructor for
  UNRESOLVED a type or class name that is not imported, not in the package, not java.lang
  OVERRIDE_ACCESS  an override with weaker access than the method it overrides (protected over public, ...)
  OVERRIDE_RETURN  an override whose generic return type does not fit the supertype's, with the supertype's type
             parameters bound through the extends / implements chain (IBE<A>.getBlockEntityType() returning
             BlockEntityType<? extends B> where B is not an A)
  UNRESOLVED_NAME  an ALL_CAPS name used as a value that is no local, field / constant of the class, its supertypes
             or outer classes, static import or type (a constant the target classes do not have, e.g. WATERLOGGED)
Precision over recall: anything with an unknown type, an unindexed supertype or a lambda parameter is skipped.
"""
import os, re, sys, pickle, hashlib, difflib
import tree_sitter_java
from tree_sitter import Language, Parser

_VERSION = hashlib.md5(open(__file__, 'rb').read()).hexdigest()
_L = Language(tree_sitter_java.language())
_P = Parser(_L)
PRIMS = {'int', 'long', 'float', 'double', 'boolean', 'byte', 'short', 'char', 'void'}
OBJ_METHODS = {'equals', 'hashCode', 'toString', 'getClass', 'notify', 'notifyAll', 'wait', 'clone', 'finalize'}
ENUM_METHODS = {'values', 'valueOf', 'ordinal', 'name', 'compareTo', 'getDeclaringClass', 'describeConstable'}
JAVA_LANG = set('''String Object Math StrictMath Integer Long Double Float Boolean Byte Short Character Number Class
Enum Record Iterable Runnable Comparable CharSequence StringBuilder StringBuffer System Thread Throwable Exception
Error RuntimeException Override Deprecated SuppressWarnings FunctionalInterface SafeVarargs Void AutoCloseable
Cloneable ThreadLocal Process ProcessBuilder Runtime Package Module ClassLoader InterruptedException Appendable
Readable SecurityManager StackTraceElement StackWalker ClassValue Iterable Character Compiler'''.split())
JDK_IFACES = {'AutoCloseable': ['close'], 'Closeable': ['close'], 'Comparable': ['compareTo'], 'Runnable': ['run'],
              'Iterable': ['iterator', 'forEach', 'spliterator'], 'Serializable': [], 'Cloneable': [],
              'Supplier': ['get'], 'Function': ['apply', 'andThen', 'compose'], 'Consumer': ['accept', 'andThen'],
              'Predicate': ['test', 'and', 'or', 'negate'], 'BiFunction': ['apply', 'andThen'],
              'BiConsumer': ['accept', 'andThen'], 'UnaryOperator': ['apply', 'andThen', 'compose'],
              'Callable': ['call'], 'IntSupplier': ['getAsInt'], 'BooleanSupplier': ['getAsBoolean'],
              'ToIntFunction': ['applyAsInt'], 'IntFunction': ['apply'], 'BiPredicate': ['test', 'and', 'or', 'negate']}
CONST_RE = re.compile(r'^[A-Z][A-Z0-9_]*[A-Z0-9]$')
CONST_SKIP_PARENTS = {'switch_label', 'enum_constant', 'scoped_identifier', 'import_declaration', 'package_declaration',
                      'labeled_statement', 'break_statement', 'continue_statement', 'inferred_parameters',
                      'formal_parameter', 'catch_formal_parameter', 'type_pattern', 'record_pattern',
                      'record_pattern_component', 'marker_annotation', 'annotation', 'spread_parameter',
                      'method_reference'}
KW = {'if', 'for', 'while', 'return', 'new', 'switch', 'catch', 'synchronized', 'super', 'this', 'throw', 'else'}


def T(n):
    return n.text.decode('utf8', 'replace')


def strip_gen(s):
    out, d = [], 0
    for ch in s:
        if ch == '<': d += 1
        elif ch == '>': d -= 1
        elif d == 0: out.append(ch)
    return ''.join(out).strip()


def tname(n):
    if n is None: return None
    t = n.type
    if t == 'generic_type':
        for c in n.children:
            if c.type in ('type_identifier', 'scoped_type_identifier'): return tname(c)
        return strip_gen(T(n))
    if t == 'array_type':
        el = n.child_by_field_name('element')
        dims = n.child_by_field_name('dimensions')
        return (tname(el) or '?') + '[]' * (T(dims).count('[') if dims is not None else 1)
    if t == 'annotated_type':
        for c in n.children:
            if c.is_named and c.type not in ('marker_annotation', 'annotation'): return tname(c)
    return strip_gen(T(n))


TYPE_NODES = {'type_identifier', 'scoped_type_identifier', 'generic_type', 'array_type', 'integral_type',
              'floating_point_type', 'boolean_type', 'void_type', 'annotated_type'}


def type_child(n):
    c = n.child_by_field_name('type')
    if c is not None: return c
    for c in n.children:
        if c.type in TYPE_NODES: return c
    return None


def has_mod(n, word):
    for c in n.children:
        if c.type == 'modifiers':
            return any(x.type == word for x in c.children)
    return False


def params_of(fp):
    ps, va = [], False
    if fp is None: return ps, va
    for c in fp.children:
        if c.type == 'formal_parameter':
            ps.append((tname(type_child(c)), T(c.child_by_field_name('name'))))
        elif c.type == 'spread_parameter':
            va = True
            nm = ''
            for x in c.children:
                if x.type == 'variable_declarator': nm = T(x.child_by_field_name('name'))
            ps.append((tname(type_child(c)) + '[]', nm))
    return ps, va


def tparams_of(n):
    tp = n.child_by_field_name('type_parameters')
    out = []
    if tp is not None:
        for c in tp.children:
            if c.type == 'type_parameter':
                for x in c.children:
                    if x.type == 'type_identifier': out.append(T(x)); break
    return out


VIS = {'private': 0, 'package': 1, 'protected': 2, 'public': 3}


def vis_of(n, in_iface=False):
    for c in n.children:
        if c.type == 'modifiers':
            for w in ('public', 'protected', 'private'):
                if any(x.type == w for x in c.children): return w
    return 'public' if in_iface else 'package'


def type_list_raw(n):
    out = []
    if n is None: return out
    for c in n.children:
        if c.type == 'type_list':
            out += [T(x) for x in c.children if x.is_named]
        elif c.is_named and c.type in TYPE_NODES:
            out.append(T(c))
    return out


def gen_args(raw):
    """'Foo<A, Bar<B>>' -> ('Foo', ['A', 'Bar<B>']); no generics -> (name, [])."""
    raw = re.sub(r'@\w+(\([^)]*\))?\s*', '', raw or '').strip()
    i = raw.find('<')
    if i < 0 or not raw.endswith('>'): return raw, []
    head, body, out, d, cur = raw[:i].strip(), raw[i + 1:-1], [], 0, ''
    for ch in body:
        if ch == '<': d += 1
        elif ch == '>': d -= 1
        if ch == ',' and d == 0: out.append(cur.strip()); cur = ''
        else: cur += ch
    if cur.strip(): out.append(cur.strip())
    return head, out


def type_list(n):
    out = []
    if n is None: return out
    for c in n.children:
        if c.type == 'type_list':
            out += [tname(x) for x in c.children if x.is_named]
        elif c.is_named and c.type in TYPE_NODES:
            out.append(tname(c))
    return out


def index_source(path, src):
    root = _P.parse(src).root_node
    fi = {'path': path, 'pkg': '', 'imports': {}, 'wild': [], 'static': [], 'types': []}
    for c in root.children:
        if c.type == 'package_declaration':
            for x in c.children:
                if x.type in ('scoped_identifier', 'identifier'): fi['pkg'] = T(x)
        elif c.type == 'import_declaration':
            st = any(x.type == 'static' for x in c.children)
            name = next((T(x) for x in c.children if x.type in ('scoped_identifier', 'identifier')), None)
            wild = any(x.type == 'asterisk' for x in c.children)
            if name is None: continue
            if st:
                if wild: fi['static'].append((name, '*'))
                else:
                    cls, _, mem = name.rpartition('.')
                    fi['static'].append((cls, mem))
            elif wild: fi['wild'].append(name)
            else: fi['imports'][name.rpartition('.')[2]] = name
        elif c.type in DECLS:
            _decl(c, fi, fi['pkg'], None)
    return fi


DECLS = {'class_declaration', 'interface_declaration', 'enum_declaration', 'record_declaration',
         'annotation_type_declaration'}


def _decl(n, fi, prefix, outer):
    simple = T(n.child_by_field_name('name'))
    fqn = (prefix + '.' if prefix else '') + simple
    kind = {'class_declaration': 'class', 'interface_declaration': 'interface', 'enum_declaration': 'enum',
            'record_declaration': 'record', 'annotation_type_declaration': 'annotation'}[n.type]
    t = {'fqn': fqn, 'simple': simple, 'kind': kind, 'outer': outer, 'file': fi['path'], 'tparams': tparams_of(n),
         'ext': [], 'impl': [], 'methods': {}, 'fields': {}, 'nested': {}, 'consts': [], 'comps': [], 'ctors': [],
         'abstract': has_mod(n, 'abstract'), 'static': has_mod(n, 'static'), 'line': n.start_point[0] + 1}
    t['ext_raw'], t['impl_raw'] = [], []
    sc = n.child_by_field_name('superclass')
    if sc is not None:
        t['ext'] = type_list(sc) or [tname(x) for x in sc.children if x.is_named]
        t['ext_raw'] = type_list_raw(sc) or [T(x) for x in sc.children if x.is_named]
    for c in n.children:
        if c.type == 'super_interfaces': t['impl'] += type_list(c); t['impl_raw'] += type_list_raw(c)
        elif c.type == 'extends_interfaces': t['ext'] += type_list(c); t['ext_raw'] += type_list_raw(c)
    if kind == 'record':
        ps, _ = params_of(n.child_by_field_name('parameters'))
        t['comps'] = ps
        t['ctors'].append(([p[0] for p in ps], False))
        for ty, nm in ps: t['fields'][nm] = {'t': ty, 'st': False}
        for ty, nm in ps: t['methods'].setdefault(nm, []).append({'p': [], 'va': False, 'st': False, 'ret': ty, 'line': t['line']})
    fi['types'].append(t)
    body = n.child_by_field_name('body')
    if body is None: return
    members = list(body.children)
    for c in list(members):
        if c.type == 'enum_body_declarations': members += list(c.children)
    for c in members:
        ct = c.type
        if ct == 'method_declaration':
            ps, va = params_of(c.child_by_field_name('parameters'))
            t['methods'].setdefault(T(c.child_by_field_name('name')), []).append({
                'p': [p[0] for p in ps], 'va': va, 'st': has_mod(c, 'static'), 'ret': tname(type_child(c)),
                'ret_raw': T(type_child(c)) if type_child(c) is not None else None,
                'vis': vis_of(c, kind in ('interface', 'annotation')),
                'tp': tparams_of(c), 'line': c.start_point[0] + 1, 'ann': _anns(c)})
        elif ct in ('constructor_declaration', 'compact_constructor_declaration'):
            ps, va = params_of(c.child_by_field_name('parameters'))
            if ct == 'compact_constructor_declaration': ps = t['comps']
            t['ctors'].append(([p[0] for p in ps], va))
        elif ct in ('field_declaration', 'constant_declaration'):
            ty = tname(type_child(c)); st = has_mod(c, 'static') or kind == 'interface'
            for d in c.children:
                if d.type == 'variable_declarator':
                    t['fields'][T(d.child_by_field_name('name'))] = {'t': ty, 'st': st}
        elif ct == 'enum_constant':
            t['consts'].append(T(c.child_by_field_name('name')))
        elif ct in DECLS:
            nm = T(c.child_by_field_name('name'))
            t['nested'][nm] = fqn + '.' + nm
            _decl(c, fi, fqn, fqn)


def _anns(n):
    out = []
    for c in n.children:
        if c.type == 'modifiers':
            for a in c.children:
                if a.type in ('marker_annotation', 'annotation'):
                    out.append(T(a.child_by_field_name('name')))
    return out


class Index:
    def __init__(self):
        self.files, self.types, self.simple = {}, {}, {}
        self.patched, self.patched_ctor, self._jdk = {}, set(), {}
        self._st = {}

    def add_root(self, root, cache_dir=None, label=''):
        root = os.path.realpath(root)
        paths = []
        for dp, _, fs in os.walk(root):
            for f in fs:
                if f.endswith('.java'): paths.append(os.path.join(dp, f))
        key = hashlib.md5((_VERSION + root + str(len(paths)) + str(max((os.path.getmtime(p) for p in paths), default=0))).encode()).hexdigest()
        cf = os.path.join(cache_dir, key + '.pkl') if cache_dir else None
        fis = None
        if cf and os.path.exists(cf):
            try: fis = pickle.load(open(cf, 'rb'))
            except Exception: fis = None
        if fis is None:
            fis = []
            for p in paths:
                try: fis.append(index_source(p, open(p, 'rb').read()))
                except Exception as e: print('jx: parse failed', p, e, file=sys.stderr)
            if cf:
                os.makedirs(cache_dir, exist_ok=True)
                pickle.dump(fis, open(cf, 'wb'))
        for fi in fis: self.add_file(fi)
        return len(fis)

    def add_file(self, fi):
        self.files[fi['path']] = fi
        for t in fi['types']:
            self.types[t['fqn']] = t
            self.simple.setdefault(t['simple'], []).append(t['fqn'])

    def load_patches(self, patches_dir):
        decl = re.compile(r'^\+\s+(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|protected|private|static|final|default|abstract|synchronized)\s+)*(?:<[^>]+>\s+)?[\w.<>\[\],? ]+?\s+(\w+)\s*\(')
        fdecl = re.compile(r'^\+ {4}(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|protected|private|static|final|volatile|transient)\s+)+[\w.<>\[\],? ]+?\s+(\w+)\s*(?:=[^;]*)?;')
        n = 0
        for dp, _, fs in os.walk(patches_dir):
            for f in fs:
                if not f.endswith('.java.patch'): continue
                rel = os.path.relpath(os.path.join(dp, f), patches_dir)[:-len('.java.patch')].replace(os.sep, '.')
                names = self.patched.setdefault(rel, set())
                simple = rel.rpartition('.')[2]
                # Record components a patch adds (``+    Type name,`` lines followed by the header's ``) {``)
                # become accessors; the ``record X(`` line itself is usually outside the hunk context.
                pend = []
                for line in open(os.path.join(dp, f), encoding='utf8', errors='replace'):
                    if line.startswith(('+++', '---')): continue
                    if line.startswith('@@'):
                        pend = []
                        continue
                    body = line[1:]
                    rc = re.match(r'^\s+(?:@\S+\s+)*[\w.]+(?:<[^;=(){}]*>)?(?:\[\])*\s+(\w+)\s*,?\s*$', body)
                    if rc and rc.group(1) not in KW:
                        if line.startswith('+'): pend.append(rc.group(1))
                    elif re.match(r'^\)\s*(?:implements\b.*)?\{', body.strip()):
                        names.update(pend)
                        pend = []
                    elif body.strip():
                        pend = []
                    if not line.startswith('+'): continue
                    m = decl.match(line)
                    if m and m.group(1) not in KW: names.add(m.group(1))
                    # Fields a patch adds (``+    public boolean restoringBlockSnapshots = false;``)
                    fm = fdecl.match(line)
                    if fm and fm.group(1) not in KW: names.add(fm.group(1))
                    if re.match(r'^\+\s+(?:public|protected|private)?\s*%s\s*\(' % re.escape(simple), line): self.patched_ctor.add(rel)
                n += 1
        return n

    # ---- resolution
    def outers(self, t):
        out, o = [], t['outer']
        while o:
            out.append(o); o = self.types[o]['outer'] if o in self.types else None
        return out

    def find_nested(self, cur, name, depth=0):
        t = self.types.get(cur)
        if not t or depth > 6: return None
        if name in t['nested']: return t['nested'][name]
        for s in self.supers(cur)[0]:
            r = self.find_nested(s, name, depth + 1)
            if r: return r
        return None

    def resolve(self, name, fpath, outers=()):
        """name (simple or dotted) -> fqn in index, or None (external / unknown)."""
        if not name or name in PRIMS: return None
        fi = self.files.get(fpath)
        if '.' in name:
            head, _, rest = name.partition('.')
            h = self.resolve(head, fpath, outers)
            if h is None: return name if name in self.types else None
            cur = h
            for r in rest.split('.'):
                cur = self.find_nested(cur, r)
                if not cur: return None
            return cur
        for o in outers:
            if self.types[o]['simple'] == name: return o
            r = self.find_nested(o, name)
            if r: return r
        if fi is None: return None
        pk = fi['pkg']
        for t in fi['types']:
            if t['simple'] == name and not t['outer']: return t['fqn']
        if name in fi['imports']:
            f = fi['imports'][name]
            return f if f in self.types else None
        c = (pk + '.' if pk else '') + name
        if c in self.types: return c
        for w in fi['wild']:
            if w + '.' + name in self.types: return w + '.' + name
        return None

    def known_name(self, name, fpath, outers=()):
        """True if the simple name is resolvable at all (index, explicit import of unindexed class, java.lang...)."""
        fi = self.files[fpath]
        base = name.partition('.')[0]
        if base in JAVA_LANG or base.endswith('Exception') or base.endswith('Error'): return True
        if base in fi['imports']: return True
        if self.resolve(base, fpath, outers): return True
        if fi['wild'] and any(not w.startswith(('net.minecraft', 'net.neoforged', 'com.mojang')) and
                              w.split('.')[0] in ('java', 'javax', 'com', 'org', 'it', 'io', 'dev') for w in fi['wild']):
            return True  # wildcard from a library we do not index
        return False

    def supers(self, fqn):
        if fqn in self._st: return self._st[fqn]
        t = self.types[fqn]
        out, complete = [], True
        self._st[fqn] = ([], True)
        outers = self.outers(t)
        for n in t['ext'] + t['impl']:
            r = self.resolve(n, t['file'], [fqn] + outers if False else outers)
            if r and r != fqn: out.append(r)
            elif n.rpartition('.')[2] in JDK_IFACES: self._jdk.setdefault(fqn, set()).update(JDK_IFACES[n.rpartition('.')[2]])
            elif n.rpartition('.')[2] not in ('Object', 'Record', 'Enum'): complete = False
        if fqn.startswith('net.minecraft.'):
            for pat in ('I%sExtension', 'I%sClientExtension', '%sExtension', '%sClientExtension'):
                for c in self.simple.get(pat % t['simple'], []):
                    if c.startswith('net.neoforged'): out.append(c)
        self._st[fqn] = (out, complete)
        return self._st[fqn]

    def hierarchy(self, fqn):
        seen, order, complete, stack = set(), [], True, [fqn]
        while stack:
            c = stack.pop(0)
            if c in seen or c not in self.types: continue
            seen.add(c); order.append(c)
            s, comp = self.supers(c)
            complete &= comp
            stack += s
        return order, complete

    def tparams_in_scope(self, t):
        out = set(t['tparams'])
        for o in self.outers(t): out |= set(self.types[o]['tparams'])
        return out

    def type_of_name(self, tn, ctx_type, extra_tp=()):
        """declared type name -> fqn (instances), None if unknown / type var / external."""
        if not tn or tn.endswith('[]'): return None
        if tn in extra_tp or tn in self.tparams_in_scope(ctx_type): return None
        return self.resolve(tn, ctx_type['file'], [ctx_type['fqn']] + self.outers(ctx_type))

    def methods(self, fqn, name):
        order, complete = self.hierarchy(fqn)
        found = []
        for c in order:
            for m in self.types[c]['methods'].get(name, []): found.append((c, m))
        sup = any(name in self.patched.get(c, ()) or name in self._jdk.get(c, ()) for c in order)
        kinds = {self.types[c]['kind'] for c in order}
        builtin = name in OBJ_METHODS or ('enum' in kinds and name in ENUM_METHODS)
        return found, complete, sup or builtin

    def bindings(self, fqn):
        """{declaring fqn: {type param: raw type text as seen from fqn}} for fqn's whole hierarchy (generic args of
        every extends / implements clause, substituted down the chain)."""
        out, stack, seen = {fqn: {}}, [fqn], set()
        while stack:
            c = stack.pop(0)
            if c in seen or c not in self.types: continue
            seen.add(c)
            t, mine = self.types[c], out.get(c, {})
            for raw in t.get('ext_raw', []) + t.get('impl_raw', []):
                head, args = gen_args(raw)
                r = self.resolve(strip_gen(head), t['file'], self.outers(t))
                if not r or r not in self.types: continue
                tps = self.types[r]['tparams']
                if args and len(args) == len(tps):
                    out.setdefault(r, {}).update({tp: mine.get(a, a) for tp, a in zip(tps, args)})
                else: out.setdefault(r, {})
                stack.append(r)
        return out

    def field(self, fqn, name):
        order, complete = self.hierarchy(fqn)
        for c in order:
            t = self.types[c]
            if name in t['fields']: return c, t['fields'][name], complete
            if name in t['consts']: return c, {'t': t['simple'], 'st': True}, complete
        sup = any(name in self.patched.get(c, ()) for c in order)
        return None, None, complete and not sup


def nargs(args):
    if args is None: return 0
    return len([c for c in args.children if c.is_named and c.type not in ('line_comment', 'block_comment')])


def arity_ok(m, n):
    k = len(m['p'])
    return k == n or (m['va'] and n >= k - 1)


class Checker:
    def __init__(self, idx):
        self.idx, self.out, self.seen, self.extra, self._ex = idx, [], set(), {}, None

    def rep(self, path, node, code, msg):
        line = node.start_point[0] + 1
        k = (path, line, code, msg)
        if k in self.seen: return
        self.seen.add(k); self.out.append(k)
        if self._ex is not None: self.extra[k] = dict(self._ex)

    def check_file(self, path):
        fi = self.idx.files[path]
        src = open(path, 'rb').read()
        root = _P.parse(src).root_node
        self.fi, self.path = fi, path
        self.walk_types(root, [])

    def walk_types(self, node, stack):
        for c in node.children:
            if c.type in DECLS:
                nm = T(c.child_by_field_name('name'))
                fqn = (stack[-1] if stack else (self.fi['pkg'] + '.' if self.fi['pkg'] else '')) + ('.' if stack else '') + nm
                if not stack: fqn = (self.fi['pkg'] + '.' if self.fi['pkg'] else '') + nm
                if fqn in self.idx.types: self.check_type(c, fqn)
                body = c.child_by_field_name('body')
                if body is not None: self.walk_types(body, stack + [fqn])
                if body is not None:
                    for x in body.children:
                        if x.type == 'enum_body_declarations': self.walk_types(x, stack + [fqn])

    def check_type(self, n, fqn):
        idx = self.idx
        t = idx.types[fqn]
        self.cls = t
        self.outers = [fqn] + idx.outers(t)
        for c in n.children:
            if c.type in ('superclass', 'super_interfaces', 'extends_interfaces'): self.visit(c, {}, t, ())
        body = n.child_by_field_name('body')
        if body is None: return
        members = list(body.children)
        for c in list(members):
            if c.type == 'enum_body_declarations': members += list(c.children)
        for c in members:
            if c.type == 'method_declaration':
                self.check_method(c, t)
            elif c.type in ('constructor_declaration', 'compact_constructor_declaration'):
                self.check_body(c, t, tparams_of(c))
            elif c.type in ('field_declaration',):
                self.check_body(c, t, ())
            elif c.type == 'enum_constant':
                self.visit(c, {}, t, ())

    def check_method(self, n, t):
        idx = self.idx
        name = T(n.child_by_field_name('name'))
        ps, va = params_of(n.child_by_field_name('parameters'))
        mtp = tparams_of(n)
        anns = _anns(n)
        if 'Override' in anns: self.check_override(n, t, name, [p[0] for p in ps], va, mtp)
        self.check_body(n, t, mtp)

    def check_override(self, n, t, name, ptypes, va, mtp):
        idx = self.idx
        self._ex = {'kind': 'override', 'cls': t['fqn'], 'name': name, 'ptypes': ptypes}
        order, complete = idx.hierarchy(t['fqn'])
        cands = []
        for c in order[1:]:
            for m in idx.types[c]['methods'].get(name, []): cands.append((c, m))
        if name in OBJ_METHODS or any(name in idx.patched.get(c, ()) or name in idx._jdk.get(c, ()) for c in order): return
        if t['kind'] == 'enum' and name in ENUM_METHODS: return
        if t['kind'] == 'record' and name in [x[1] for x in t['comps']]: return
        if not cands:
            if complete: self.rep(self.path, n, 'OVERRIDE', f"{t['simple']}.{name}: no such method in supertypes {[idx.types[c]['simple'] for c in order[1:]][:6]}")
            return
        same = [(c, m) for c, m in cands if arity_ok(m, len(ptypes)) or True and len(m['p']) == len(ptypes)]
        same = [(c, m) for c, m in cands if len(m['p']) == len(ptypes)]
        if not same:
            ar = sorted({len(m['p']) for _, m in cands})
            self.rep(self.path, n, 'OVERRIDE', f"{t['simple']}.{name}: {len(ptypes)} params, supertypes have {ar}: " + '; '.join(
                f"{idx.types[c]['simple']}({', '.join(m['p'])})" for c, m in cands[:3]))
            return
        tps = idx.tparams_in_scope(t) | set(mtp)
        matched = []
        for c, m in same:
            ctps = idx.tparams_in_scope(idx.types[c]) | set(m.get('tp', []))
            ok = True
            for mine, theirs in zip(ptypes, m['p']):
                a, b = mine.rpartition('.')[2], theirs.rpartition('.')[2]
                if a == b or theirs in ctps or mine in tps or theirs.rstrip('[]') in ctps: continue
                ok = False; break
            if ok: matched.append((c, m))
        if matched:
            self.check_override_access(n, t, name, matched)
            self.check_override_return(n, t, name, matched)
            return
        self.rep(self.path, n, 'OVERRIDE', f"{t['simple']}.{name}({', '.join(ptypes)}) differs from " + ' | '.join(
            f"{idx.types[c]['simple']}.{name}({', '.join(m['p'])})" for c, m in same[:3]))

    def check_override_access(self, n, t, name, matched):
        mine = vis_of(n, t['kind'] in ('interface', 'annotation'))
        worst = max(matched, key=lambda cm: VIS.get(cm[1].get('vis', 'private'), 0))
        theirs = worst[1].get('vis')
        if theirs and VIS[mine] < VIS[theirs]:
            self.rep(self.path, n, 'OVERRIDE_ACCESS', f"{t['simple']}.{name} is {mine}; "
                     f"{self.idx.types[worst[0]]['simple']}.{name} is {theirs} (an override can't narrow access)")

    def _sub(self, fqn, sup):
        return fqn == sup or sup in self.idx.hierarchy(fqn)[0]

    def check_override_return(self, n, t, name, matched):
        """Generic return types: BlockEntityType<? extends B> must fit BlockEntityType<? extends T> with T bound."""
        idx = self.idx
        tc = type_child(n)
        if tc is None: return
        mh, margs = gen_args(T(tc))
        if not margs: return
        binds = idx.bindings(t['fqn'])
        for c, m in matched:
            th, targs = gen_args(m.get('ret_raw'))
            if strip_gen(th).rpartition('.')[2] != strip_gen(mh).rpartition('.')[2] or len(targs) != len(margs): continue
            b = binds.get(c, {})
            for mine, theirs in zip(margs, targs):
                wild_m, wild_t = mine.startswith('?'), theirs.startswith('?')
                bm = re.sub(r'^\?\s*extends\s+', '', mine)
                bt = re.sub(r'^\?\s*extends\s+', '', theirs)
                if bm in ('?',) or bt in ('?',) or '<' in bm: continue
                param = bt if bt in b else None
                bt = b.get(bt, bt)
                if bt in idx.tparams_in_scope(idx.types[c]) or '<' in bt or bt.startswith('?'): continue
                rm = idx.type_of_name(strip_gen(bm), t)
                rt = idx.resolve(strip_gen(bt), t['file'], [t['fqn']] + idx.outers(t)) or \
                    idx.resolve(strip_gen(bt), idx.types[c]['file'], [c] + idx.outers(idx.types[c]))
                if not rm or not rt: continue
                fits = self._sub(rm, rt) if (wild_m and wild_t) or (not wild_m and wild_t) else rm == rt
                if not fits:
                    self.rep(self.path, n, 'OVERRIDE_RETURN', f"{t['simple']}.{name} returns {T(tc)}, but "
                             f"{idx.types[c]['simple']}.{name} needs {m.get('ret_raw')}"
                             f"{f' ({param} = {bt} here)' if param else ''}: "
                             f"{idx.types[rm]['simple']} is not a {idx.types[rt]['simple']}")
                    return

    # ---- bodies
    def check_body(self, n, t, mtp):
        env = {}
        for c in n.children:
            if c.type == 'formal_parameters':
                for p in c.children:
                    if p.type == 'formal_parameter':
                        env[T(p.child_by_field_name('name'))] = self.decl_type(tname(type_child(p)), t, mtp)
                    elif p.type == 'spread_parameter':
                        for x in p.children:
                            if x.type == 'variable_declarator': env[T(x.child_by_field_name('name'))] = None
        if n.type == 'compact_constructor_declaration':
            for ty, nm in t['comps']: env[nm] = self.decl_type(ty, t, mtp)
        self.visit(n, env, t, tuple(mtp))

    def decl_type(self, tn, t, mtp):
        return self.idx.type_of_name(tn, t, mtp)

    def visit(self, n, env, t, mtp):
        ty = n.type
        idx = self.idx
        if ty == 'object_creation_expression':
            self.check_new(n, env, t, mtp)
            for c in n.children:
                if c.type == 'class_body': continue  # anonymous class bodies are not analysed
                self.visit(c, env, t, mtp)
            return
        if ty == 'lambda_expression':
            env = dict(env)
            p = n.child_by_field_name('parameters')
            if p is not None:
                for x in p.children:
                    if x.type == 'identifier': env[T(x)] = None
                    elif x.type in ('formal_parameter', 'inferred_parameters'):
                        for y in x.children:
                            if y.type == 'identifier': env[T(y)] = None
                if p.type == 'identifier': env[T(p)] = None
        elif ty == 'local_variable_declaration':
            tn = tname(type_child(n))
            for d in n.children:
                if d.type != 'variable_declarator': continue
                nm = T(d.child_by_field_name('name'))
                val = d.child_by_field_name('value')
                if val is not None: self.visit(val, env, t, mtp)
                if tn == 'var':
                    r = self.etype(val, env, t, mtp) if val is not None else None
                    env[nm] = r[1] if r and r[0] == 'v' else None
                else:
                    env[nm] = self.decl_type(tn, t, mtp)
            self.check_typename(type_child(n), t, mtp)
            return
        elif ty == 'enhanced_for_statement':
            tn = tname(n.child_by_field_name('type'))
            nm = n.child_by_field_name('name')
            if nm is not None: env[T(nm)] = None if tn == 'var' else self.decl_type(tn, t, mtp)
        elif ty == 'catch_formal_parameter':
            for x in n.children:
                if x.type == 'identifier': env[T(x)] = None
        elif ty == 'type_pattern' or ty == 'record_pattern':
            tc = type_child(n)
            idn = [x for x in n.children if x.type == 'identifier']
            if tc is not None and idn: env[T(idn[-1])] = self.decl_type(tname(tc), t, mtp)
        elif ty == 'instanceof_expression':
            pat = n.child_by_field_name('pattern')
            if pat is None:
                # `x instanceof Foo name`: tree-sitter puts the binding in field 'name' (the left side may be any
                # expression, so don't count identifiers among the children)
                kids = [c for c in n.children if c.type in TYPE_NODES]
                nm = n.child_by_field_name('name')
                if kids and nm is not None: env[T(nm)] = self.decl_type(tname(kids[-1]), t, mtp)
        elif ty == 'identifier' and CONST_RE.match(T(n)):
            self.check_const(n, env, t)
        elif ty == 'method_invocation':
            self.check_call(n, env, t, mtp)
        elif ty == 'field_access':
            self.check_field(n, env, t, mtp)
        elif ty in ('type_identifier', 'scoped_type_identifier') and n.parent.type not in ('scoped_type_identifier',):
            self.check_typename(n, t, mtp)
        elif ty in ('marker_annotation', 'annotation'):
            nm = n.child_by_field_name('name')
            if nm is not None: self.check_name(nm, T(nm), t, mtp)
        elif ty in ('formal_parameter', 'spread_parameter'):
            self.check_typename(type_child(n), t, mtp)
        for c in n.children:
            self.visit(c, env, t, mtp)

    def check_const(self, n, env, t):
        """ALL_CAPS identifier used as a value: local, field / constant (class, supers, outers), static import or
        type. Only reported when every hierarchy involved is fully indexed."""
        p = n.parent
        if p is None or p.type in CONST_SKIP_PARENTS: return
        fld = None
        for i, ch in enumerate(p.children):
            if ch.id == n.id: fld = p.field_name_for_child(i); break
        if fld in ('name', 'field', 'key', 'label') and p.type != 'method_invocation': return
        if p.type == 'method_invocation' and fld == 'name': return
        name = T(n)
        if name in env: return
        a = p
        while a is not None:  # anonymous / enum constant bodies declare their own members: not analysed
            if a.type == 'class_body' and a.parent is not None and a.parent.type in ('enum_constant', 'object_creation_expression'): return
            a = a.parent
        idx = self.idx
        complete = True
        for o in [t['fqn']] + idx.outers(t):
            c, f, comp = idx.field(o, name)
            if f is not None: return
            complete &= comp
        for cls, mem in self.fi['static']:
            if mem == name: return
            if mem == '*':
                r = cls if cls in idx.types else None
                if r is None: return  # unindexed class: may have it
                if idx.field(r, name)[1] is not None: return
        if idx.known_name(name, self.path, self.outers): return
        if not complete: return
        self.rep(self.path, n, 'UNRESOLVED_NAME', f"{name} is not a local, a field / constant of {t['simple']} "
                 f"(or its supertypes / outer classes), a static import or a type")

    def check_typename(self, tn, t, mtp):
        if tn is None: return
        for x in self.iter_types(tn): self.check_name(x, T(x), t, mtp)

    def iter_types(self, n):
        if n.type in ('type_identifier', 'scoped_type_identifier'):
            yield n; return
        for c in n.children:
            yield from self.iter_types(c)

    def check_name(self, node, name, t, mtp):
        idx = self.idx
        self._ex = {'kind': 'type', 'name': name}
        base = name.partition('.')[0]
        if base in mtp or base in idx.tparams_in_scope(t) or base in PRIMS or base == 'var': return
        if '.' in name and (name in idx.types or name.partition('.')[0] in ('java', 'javax', 'net', 'com', 'org', 'it', 'io', 'dev')): return
        if idx.known_name(name, self.path, self.outers): return
        self.rep(self.path, node, 'UNRESOLVED', f"type {name} is not imported or in scope")

    # ---- expression types: ('v', fqn) value | ('t', fqn) type reference | None
    def etype(self, n, env, t, mtp):
        idx = self.idx
        if n is None: return None
        ty = n.type
        if ty == 'parenthesized_expression':
            for c in n.children:
                if c.is_named: return self.etype(c, env, t, mtp)
        if ty == 'identifier':
            nm = T(n)
            if nm in env: return ('v', env[nm]) if env[nm] else None
            f = self.find_field(nm, t)
            if f is not None: return ('v', f) if f else None
            r = idx.resolve(nm, self.path, self.outers)
            return ('t', r) if r else None
        if ty == 'this': return ('v', t['fqn'])
        if ty == 'cast_expression':
            tc = n.child_by_field_name('type') or type_child(n)
            r = idx.type_of_name(tname(tc), t, mtp)
            return ('v', r) if r else None
        if ty == 'object_creation_expression':
            tc = n.child_by_field_name('type')
            r = idx.type_of_name(tname(tc), t, mtp) if tc is not None else None
            return ('v', r) if r else None
        if ty == 'field_access':
            o = self.etype(n.child_by_field_name('object'), env, t, mtp)
            fld = T(n.child_by_field_name('field'))
            if not o: return None
            if o[0] == 't':
                nest = idx.find_nested(o[1], fld)
                if nest: return ('t', nest)
            c, f, _ = idx.field(o[1], fld)
            if f is None: return None
            r = idx.type_of_name(f['t'], idx.types[c], ())
            return ('v', r) if r else None
        if ty == 'method_invocation':
            r = self.resolve_call(n, env, t, mtp)
            if not r: return None
            rets = set()
            for c, m in r:
                tn = m['ret']
                if tn is None or tn == 'void': return None
                rets.add(idx.type_of_name(tn, idx.types[c], m.get('tp', ())))
            if len(rets) == 1:
                x = rets.pop()
                return ('v', x) if x else None
            return None
        return None

    def find_field(self, name, t):
        """identifier as a field of this class / supers / outers: fqn | '' (exists, unknown type) | None."""
        idx = self.idx
        for o in [t['fqn']] + idx.outers(t):
            c, f, _ = idx.field(o, name)
            if f is not None:
                r = idx.type_of_name(f['t'], idx.types[c], ())
                return r or ''
        return None

    def resolve_call(self, n, env, t, mtp):
        """candidate (declaring fqn, method) list for an invocation, or None when the receiver is unknown."""
        idx = self.idx
        name = T(n.child_by_field_name('name'))
        args = n.child_by_field_name('arguments')
        na = nargs(args)
        obj = n.child_by_field_name('object')
        if obj is None:
            for o in [t['fqn']] + idx.outers(t):
                found, complete, sup = idx.methods(o, name)
                ok = [(c, m) for c, m in found if arity_ok(m, na)]
                if ok: return ok
            return None
        if obj.type == 'super': return None
        r = self.etype(obj, env, t, mtp)
        if not r: return None
        found, complete, sup = idx.methods(r[1], name)
        ok = [(c, m) for c, m in found if arity_ok(m, na)]
        return ok or None

    def check_call(self, n, env, t, mtp):
        idx = self.idx
        name = T(n.child_by_field_name('name'))
        args = n.child_by_field_name('arguments')
        na = nargs(args)
        obj = n.child_by_field_name('object')
        self._ex = {'kind': 'method', 'name': name, 'nargs': na, 'cls': t['fqn']}
        if obj is None:
            if any(m == name or m == '*' for _, m in self.fi['static']): return
            ctxs = [t['fqn']] + idx.outers(t)
            allc = True
            for o in ctxs:
                found, complete, sup = idx.methods(o, name)
                if found or sup: 
                    if any(arity_ok(m, na) for _, m in found) or sup: return
                allc &= complete
            if not allc: return
            have = [m for o in ctxs for _, m in idx.methods(o, name)[0]]
            if have: self.rep(self.path, n, 'ARITY', f"{name}() called with {na} args; declared with {sorted({len(m['p']) for m in have})}")
            else: self.rep(self.path, n, 'NO_MEMBER', f"{t['simple']} has no method {name}" + self.sugg(name, t['fqn']))
            return
        if obj.type in ('super', 'this'): 
            if obj.type == 'super': return
        r = self.etype(obj, env, t, mtp)
        if not r: return
        fq = r[1]
        self._ex['cls'] = fq
        found, complete, sup = idx.methods(fq, name)
        if sup or not complete: return
        if any(arity_ok(m, na) for _, m in found): return
        simple = idx.types[fq]['simple']
        if found and complete:
            self.rep(self.path, n, 'ARITY', f"{simple}.{name}() called with {na} args; declared: " + '; '.join(
                f"({', '.join(m['p'])})" for _, m in found[:4]))
        elif complete:
            self.rep(self.path, n, 'NO_MEMBER', f"{simple} has no method {name}" + self.sugg(name, fq))

    def check_field(self, n, env, t, mtp):
        idx = self.idx
        o = n.child_by_field_name('object')
        fld = n.child_by_field_name('field')
        if fld is None or o is None or T(fld) in ('length', 'class', 'this'): return
        if o.type in ('this', 'super'): return
        r = self.etype(o, env, t, mtp)
        if not r: return
        name = T(fld)
        self._ex = {'kind': 'field', 'name': name, 'cls': r[1]}
        c, f, complete = idx.field(r[1], name)
        if f is not None: return
        if r[0] == 't' and idx.find_nested(r[1], name): return
        if complete: self.rep(self.path, n, 'NO_MEMBER', f"{idx.types[r[1]]['simple']} has no field {name}" + self.sugg(name, r[1], fields=True))

    def check_new(self, n, env, t, mtp):
        idx = self.idx
        tc = n.child_by_field_name('type')
        if tc is None: return
        self.check_typename(tc, t, mtp)
        r = idx.type_of_name(tname(tc), t, mtp)
        if not r: return
        ct = idx.types[r]
        self._ex = {'kind': 'ctor', 'cls': r}
        if r in idx.patched_ctor or ct['kind'] in ('interface', 'enum'): return
        args = n.child_by_field_name('arguments')
        na = nargs(args)
        ctors = ct['ctors'] or [([], False)]
        if any(len(p) == na or (va and na >= len(p) - 1) for p, va in ctors): return
        self.rep(self.path, n, 'CTOR', f"new {ct['simple']}({na} args); constructors: " + '; '.join(f"({', '.join(p)})" for p, _ in ctors[:4]))

    def sugg(self, name, fq, fields=False):
        idx = self.idx
        order, _ = idx.hierarchy(fq)
        pool = []
        for c in order:
            pool += (list(idx.types[c]['fields']) + idx.types[c]['consts']) if fields else list(idx.types[c]['methods'])
        m = difflib.get_close_matches(name, pool, n=3, cutoff=0.6)
        return f"; similar: {m}" if m else ''


def build_index(roots, cache_dir=None, patches=None):
    idx = Index()
    for r in roots:
        if r and os.path.isdir(r): idx.add_root(r, cache_dir)
    if patches and os.path.isdir(patches): idx.load_patches(patches)
    return idx


def run_check(idx, files):
    ck = Checker(idx)
    for f in files:
        f = os.path.realpath(f)
        if f in idx.files: ck.check_file(f)
    return sorted(ck.out)
