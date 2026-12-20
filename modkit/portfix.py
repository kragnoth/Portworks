"""Draft fixes `modkit port` applies after migrate + xform (all text level, each returns (text, notes)).

- typed receivers: members renamed on one port class (Create's ProcessingInventory kept the old
  ItemStackHandler names; the port's is a transfer-API handler: getStackInSlot -> getStack, ...), applied only to
  fields / variables declared with that type (in the draft or anywhere in the project) so same-named calls on other
  types stay.
- strip: methods that only serve unported features (contraptions, ponder, JEI animations), found by parameter types
  or names, replaced by a one-line comment.
- auto imports: simple type names used in the draft that are neither imported, declared, in the same package nor
  java.lang, and match exactly one class in the index (preferring the project, then Minecraft / NeoForge).
- unresolvable imports: imports of classes in an indexed package that doesn't have them are dropped when the
  simple name is no longer used.

Rules live in modkit_rules.json under the keys of PORTFIX_DEFAULTS (see `load_portfix`).
"""
import json
import os
import re

PORTFIX_DEFAULTS = {
    'typed': [
        {'type': 'ProcessingInventory',
         'map': {'getStackInSlot': 'getStack', 'setStackInSlot': 'setStack', 'getSlots': 'size'},
         'note': "port ProcessingInventory (transfer API)"},
    ],
    # contraption-render / ponder / Flywheel parameters only: MovementContext, AbstractContraptionEntity and
    # ContraptionWorld are ported since C1a, so methods taking them are kept
    'strip_param_types': r'\b(?:VirtualRenderWorld|ContraptionMatrices|PonderLevel|PonderSceneBuilder|'
                         r'SceneBuilder|SceneBuildingUtil|VisualizationContext)\b',
    'strip_names': ['getJEISubCategory', 'addRequiredMachines', 'renderInContraption', 'createVisual',
                    'createRenderBoundingBox'],
}
STRIP_WHY = {'createRenderBoundingBox': 'moved to the renderer\'s getRenderBoundingBox (modkit port does it)'}

JAVA_LANG_EXTRA = set('''Override Deprecated SuppressWarnings FunctionalInterface SafeVarargs Iterable Comparable
Runnable Thread Exception RuntimeException IllegalArgumentException IllegalStateException
UnsupportedOperationException NullPointerException IndexOutOfBoundsException ArithmeticException ClassCastException
Error AssertionError Throwable Void Enum Record CharSequence StringBuilder StringBuffer System Character Cloneable
AutoCloseable Process Runtime ThreadLocal InterruptedException CloneNotSupportedException NumberFormatException'''
                      .split())


def load_portfix(root):
    cfg = dict(PORTFIX_DEFAULTS)
    p = os.path.join(root, 'modkit_portfix.json')
    if os.path.exists(p):
        cfg.update(json.load(open(p)))
    return cfg


# ------------------------------------------------------------------ helpers

def code_only(text):
    """blank out comments and string / char literals (same length, so offsets stay valid)."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith('//', i):
            j = text.find('\n', i)
            j = n if j < 0 else j
            out.append(' ' * (j - i)); i = j
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r'[^\n]', ' ', text[i:j])); i = j
        elif text.startswith('"""', i):
            j = text.find('"""', i + 3)
            j = n if j < 0 else j + 3
            out.append(re.sub(r'[^\n]', ' ', text[i:j])); i = j
        elif c in '"\'':
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == '\\' else 1
            j = min(j + 1, n)
            out.append(c + ' ' * (j - i - 2) + c if j - i >= 2 else ' ' * (j - i)); i = j
        else:
            out.append(c); i += 1
    return ''.join(out)


def match_brace(code, open_pos):
    """index after the brace closing the one at open_pos (code = code_only text)."""
    depth = 0
    for k in range(open_pos, len(code)):
        if code[k] == '{': depth += 1
        elif code[k] == '}':
            depth -= 1
            if depth == 0: return k + 1
    return len(code)


METHOD_RE = re.compile(
    r'^([ \t]*)((?:@[\w.]+(?:\([^)]*\))?\s+)*)((?:(?:public|protected|private|static|final|abstract|synchronized|default)\s+)*)'
    r'(?:<[^>]+>\s+)?([\w.<>\[\], ?]+?)\s+(\w+)\s*\(([^)]*)\)\s*(?:throws [\w., ]+)?\s*\{', re.M)


def methods(text):
    """[(start, end, name, params)] of method declarations with bodies (start includes annotations + javadoc)."""
    code = code_only(text)
    out = []
    for m in METHOD_RE.finditer(code):
        if m.group(5) in ('if', 'for', 'while', 'switch', 'catch', 'synchronized', 'return', 'new'): continue
        if m.group(4).strip() in ('new', 'return', 'else'): continue
        start = m.start()
        # include a javadoc / block comment right above
        before = text[:start]
        jd = re.search(r'/\*\*(?:(?!\*/).)*\*/[ \t]*\n$', before, re.S)
        if jd: start = jd.start()
        end = match_brace(code, m.end() - 1)
        if end < len(text) and text[end] == '\n': end += 1
        out.append((start, end, m.group(5), m.group(6)))
    return out


# ------------------------------------------------------------------ typed receivers

def project_fields_of_type(java_roots, type_name):
    names = set()
    rx = re.compile(r'\b' + re.escape(type_name) + r'\s+(\w+)\s*[;=]')
    for root in java_roots:
        for dp, _, fs in os.walk(root):
            for f in fs:
                if f.endswith('.java'):
                    try: names |= set(rx.findall(open(os.path.join(dp, f), encoding='utf8', errors='replace').read()))
                    except OSError: pass
    return names


def typed_receivers(text, cfg, java_roots=()):
    notes = []
    for entry in cfg.get('typed', []):
        t = entry['type']
        names = set(re.findall(r'\b' + re.escape(t) + r'(?:<[^>]*>)?\s+(\w+)\s*[;=,)]', text))
        names |= project_fields_of_type(java_roots, t)
        if not names: continue
        recv = r'((?:\b\w+\.)?\b(?:' + '|'.join(sorted(map(re.escape, names))) + r'))'
        n_total = 0
        for old, new in entry['map'].items():
            text, n = re.subn(recv + r'\s*\.\s*' + re.escape(old) + r'\(', r'\1.' + new + '(', text)
            n_total += n
        if n_total: notes.append(f"typed x{n_total}: {t} ({entry.get('note', '')})")
    return text, notes


# ------------------------------------------------------------------ strip

def strip_methods(text, cfg):
    types = re.compile(cfg.get('strip_param_types') or r'(?!)')
    names = set(cfg.get('strip_names') or ())
    notes = []
    for start, end, name, params in reversed(methods(text)):
        if name in names or types.search(params):
            indent = re.match(r'[ \t]*', text[start:]).group(0)
            why = STRIP_WHY.get(name, 'not ported (contraptions / ponder / JEI animation)')
            text = text[:start] + f'{indent}// port: {name} {why}\n' + text[end:]
            notes.append(f'stripped {name}')
    return text, notes[::-1]



# ------------------------------------------------------------------ packets

PACKET_HEAD = re.compile(r'\b(record|class)\s+(\w+)\b[^{;]*?\bimplements\b[^{]*?\b(Server|Client)boundPacketPayload\b')


def packets(text):
    """Create / Catnip packets -> NeoForge payloads (the port's AllPackets pattern, see ValueSettingsPacket):
    implements CustomPacketPayload, TYPE + type() in place of getTypeProvider(), a static handle(packet, context)
    calling Create's handle(ServerPlayer / LocalPlayer). `modkit register` adds the AllPackets lines."""
    notes = []
    while True:
        code = code_only(text)
        m = PACKET_HEAD.search(code)
        if not m: break
        name, side = m.group(2), m.group(3)
        hs, he = m.start(), m.end()
        text = text[:hs] + re.sub(r'\b(?:Server|Client)boundPacketPayload\b', 'CustomPacketPayload', text[hs:he], 1) + text[he:]
        code = code_only(text)
        body_open = code.index('{', hs)
        body_end = match_brace(code, body_open)
        gm = re.compile(r'(?:@Override\s*)?public\s+PacketTypeProvider\s+getTypeProvider\(\)\s*\{\s*return\s+AllPackets\.(\w+)\s*;\s*\}')
        g = gm.search(text, body_open, body_end)
        player = 'ServerPlayer' if side == 'Server' else 'LocalPlayer'
        pid = g.group(1).lower() if g else re.sub(r'(?<=[a-z0-9])([A-Z])', r'_\1', name).lower()
        line_start = text.rfind('\n', 0, g.start()) + 1 if g else body_open + 1
        ind = re.match(r'[ \t]*', text[line_start:]).group(0) if g else '\t'
        gen = (f'public static final Type<{name}> TYPE = new Type<>(Create.asResource("{pid}"));\n\n'
               f'{ind}@Override\n{ind}public Type<? extends CustomPacketPayload> type() {{\n{ind}\treturn TYPE;\n{ind}}}\n\n'
               f'{ind}/** NeoForge handler (registered in AllPackets): Create\'s handle({player}). */\n'
               f'{ind}public static void handle({name} packet, IPayloadContext context) {{\n'
               f'{ind}\tpacket.handle(({player}) context.player());\n{ind}}}')
        if g:
            text = text[:g.start()] + gen + text[g.end():]
        else:
            text = text[:body_open + 1] + '\n' + ind + gen + '\n' + text[body_open + 1:]
        code = code_only(text)
        body_end = match_brace(code, code.index('{', hs))
        hm = re.compile(r'(?:@Override\s*)?(?:@OnlyIn\(Dist\.\w+\)\s*)?(public\s+void\s+handle\(\s*' + player + r'\s+\w+\s*\))')
        h = hm.search(text, hs, body_end)
        if h: text = text[:h.start()] + h.group(1) + text[h.end():]
        notes.append(f'packet {name} -> CustomPacketPayload ({"to server" if side == "Server" else "to client"}, id {pid})')
    # Subclasses of the port's BlockEntityConfigurationPacket (a CustomPacketPayload with its own static handle):
    # only getTypeProvider() -> TYPE + type(); AllPackets registers them with BlockEntityConfigurationPacket::handle.
    cm = re.search(r'\bclass\s+(\w+)\s+extends\s+BlockEntityConfigurationPacket\b', code_only(text))
    if cm:
        name = cm.group(1)
        g = re.search(r'(?:@Override\s*)?public\s+PacketTypeProvider\s+getTypeProvider\(\)\s*\{\s*return\s+AllPackets\.(\w+)\s*;\s*\}', text)
        if g:
            line_start = text.rfind('\n', 0, g.start()) + 1
            ind = re.match(r'[ \t]*', text[line_start:]).group(0)
            pid = g.group(1).lower()
            gen = (f'public static final Type<{name}> TYPE = new Type<>(Create.asResource("{pid}"));\n\n'
                   f'{ind}@Override\n{ind}public Type<? extends CustomPacketPayload> type() {{\n{ind}\treturn TYPE;\n{ind}}}')
            text = text[:g.start()] + gen + text[g.end():]
            notes.append(f'packet {name} (BlockEntityConfigurationPacket) -> TYPE + type(), id {pid}; '
                         f'AllPackets: registrar.playToServer({name}.TYPE, {name}.STREAM_CODEC, BlockEntityConfigurationPacket::handle)')
    if notes:
        text = _packet_imports(text)
    return text, notes


def _packet_imports(text):
    """Imports the generated packet code needs; Create's AllPackets enum is gone in the port."""
    text = re.sub(r'^import com\.simibubi\.create\.AllPackets;\n', '', text, flags=re.M)
    need = ['com.simibubi.create.Create', 'net.minecraft.network.protocol.common.custom.CustomPacketPayload']
    if 'IPayloadContext' in text:
        need.append('net.neoforged.neoforge.network.handling.IPayloadContext')
    for imp in need:
        if re.search(r'^import ' + re.escape(imp) + ';', text, re.M) or imp.endswith('.Create') and re.search(r'^package com\.simibubi\.create;', text, re.M):
            continue
        m = re.search(r'^import [^\n]+\n', text, re.M) or re.search(r'^package [^\n]+\n', text, re.M)
        at = m.start() if m.group(0).startswith('import') else m.end()
        text = text[:at] + ('' if m.group(0).startswith('import') else '\n') + f'import {imp};\n' + text[at:]
    return text

# ------------------------------------------------------------------ imports

def _imports(text):
    return re.findall(r'^import\s+(static\s+)?([\w.]+?)(\.\*)?;', text, re.M)


def auto_imports(text, idx, pkg, project_prefixes=('com.simibubi.',)):
    """add imports for unambiguous type names the draft uses but doesn't import."""
    code = code_only(text)
    body = re.sub(r'^(?:package|import)[^\n]*\n', '', code, flags=re.M)
    imported = {n.rpartition('.')[2] for st, n, w in _imports(text) if not st and not w}
    wild = [n for st, n, w in _imports(text) if w and not st]
    declared = set(re.findall(r'\b(?:class|interface|enum|record|@interface)\s+(\w+)', code))
    for m in re.finditer(r'<([^<>]*)>', code):  # type parameters (class / method generics)
        for p in re.findall(r'(?:^|,)\s*([A-Z]\w{0,2})\s*(?:extends\b|,|$)', m.group(1)): declared.add(p)
    used = set(re.findall(r'(?<![\w.@"])([A-Z][a-z]\w*)\b', body))
    used |= set(re.findall(r'\bnew\s+([A-Z]\w*)', body)) | set(re.findall(r'\b([A-Z][a-z]\w*)\s*::', body))
    used |= set(re.findall(r'(?<![\w.])([A-Z][a-z]\w*)\.(?=[A-Za-z_])', body))
    add = []
    for name in sorted(used - imported - declared - JAVA_LANG_EXTRA):
        if (pkg + '.' + name) in idx.types: continue
        if any((w + '.' + name) in idx.types for w in wild): continue
        cands = [f for f in idx.simple.get(name, ()) if not idx.types[f].get('outer')]
        cands = [f for f in cands if f.startswith(('net.minecraft.', 'net.neoforged.', 'com.mojang.') + tuple(project_prefixes))]
        if not cands: continue
        if len(cands) > 1:
            proj = [f for f in cands if f.startswith(tuple(project_prefixes))]
            cands = proj if len(proj) == 1 else cands
        if len(cands) != 1: continue
        if cands[0].rpartition('.')[0] in ('java.lang', pkg): continue
        add.append(cands[0])
    if not add: return text, []
    lines = ''.join(f'import {f};\n' for f in add)
    m = list(re.finditer(r'^import [^\n]*\n', text, re.M))
    pos = m[-1].end() if m else (re.search(r'^package [^\n]*\n', text, re.M).end() if re.search(r'^package ', text, re.M) else 0)
    text = text[:pos] + ('' if m else '\n') + lines + text[pos:]
    return text, [f'auto-import {", ".join(a.rpartition(".")[2] for a in add)}']


def drop_dead_imports(text, idx, pkgs):
    """remove imports of missing classes in indexed packages when the simple name is unused."""
    code = code_only(text)
    body = re.sub(r'^(?:package|import)[^\n]*\n', '', code, flags=re.M)
    notes = []
    for st, name, w in _imports(text):
        if st or w or name in idx.types: continue
        parts = name.split('.')
        pk_i = next((i for i in range(len(parts) - 1, 0, -1) if '.'.join(parts[:i]) in pkgs), None)
        if pk_i is None: continue
        if any('.'.join(parts[:j]) in idx.types for j in range(pk_i + 1, len(parts))): continue
        simple = parts[-1]
        if re.search(r'\b' + re.escape(simple) + r'\b', body): continue
        text = re.sub(r'^import\s+' + re.escape(name) + r';\n', '', text, flags=re.M)
        notes.append(simple)
    return text, ([f'dropped imports {", ".join(notes)}'] if notes else [])


def apply_all(text, idx, pkgs, pkg, cfg, java_roots=()):
    notes = []
    for step in (lambda t: typed_receivers(t, cfg, java_roots), lambda t: strip_methods(t, cfg), packets):
        text, n = step(text); notes += n
    text, n = drop_dead_imports(text, idx, pkgs); notes += n
    text, n = auto_imports(text, idx, pkg); notes += n
    return text, notes
