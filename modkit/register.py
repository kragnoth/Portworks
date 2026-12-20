"""`modkit register`: registry wiring for ported content, translated from Create's Registrate entries.

Without arguments it fills every registry member the project code references but the registries lack
(AllBlocks / AllItems / AllBlockEntityTypes / AllPartialModels / AllRecipeTypes / AllSoundEvents); block ids or
Create field names as arguments add those blocks even if nothing references them yet. Per block it also writes the
item, mineable tags, stress impact / capacity, creative-tab entry, model render_type (Create's addLayer), the block
entity (+ renderer and capability listener when the ported classes have them); per recipe type the client recipe
sync. Dry run by default: prints what it would insert where; --apply edits the files (imports added with
portfix.auto_imports). Everything it can't translate is listed as TODO.
"""
import json
import os
import re

import portfix

REG_FILES = {
    'AllBlocks': 'AllBlocks.java', 'AllItems': 'AllItems.java', 'AllBlockEntityTypes': 'AllBlockEntityTypes.java',
    'AllPartialModels': 'AllPartialModels.java', 'AllRecipeTypes': 'AllRecipeTypes.java',
    'AllSoundEvents': 'AllSoundEvents.java',
}
PROP_HELPERS = {'stone': 'stone', 'wooden': 'wooden', 'copperMetal': 'copperMetal', 'softMetal': 'softMetal',
                'netheriteMetal': 'netheriteMetal'}
LAYER = {'cutoutMipped': 'minecraft:cutout', 'cutout': 'minecraft:cutout', 'translucent': 'minecraft:translucent'}


# ------------------------------------------------------------------ source scanning

def statement(text, field):
    """the `public static final ... FIELD = ...;` statement (or comma-list member up to the next one) in Create."""
    code = portfix.code_only(text)
    m = re.search(r'(?:public static final [^=;]*?\b|,\s*)' + re.escape(field) + r'\s*=', code)
    if not m: return None
    depth, i = 0, m.end()
    while i < len(code):
        ch = code[i]
        if ch in '([{': depth += 1
        elif ch in ')]}': depth -= 1
        elif depth == 0 and ch in ';,': break
        i += 1
    return text[m.end():i].strip()


def defined_fields(text):
    code = portfix.code_only(text)
    names = set(re.findall(r'public static final [\w.<>?, \[\]]+?\s+([A-Z][A-Z0-9_]*)\s*[=;]', code))
    # comma-continued declarations: `A = x(..),\n B = y(..)`
    names |= set(re.findall(r',\s*([A-Z][A-Z0-9_]*)\s*=', code))
    names |= set(re.findall(r'^\s*([A-Z][A-Z0-9_]*)\s*\(', code, re.M))  # enum constants
    return names


def referenced(java_roots, reg):
    out = set()
    rx = re.compile(r'\b' + reg + r'\.([A-Z][A-Z0-9_]+)\b')
    for root in java_roots:
        for dp, _, fs in os.walk(root):
            for f in fs:
                if f.endswith('.java') and f != REG_FILES[reg]:
                    txt = open(os.path.join(dp, f), encoding='utf8', errors='replace').read()
                    out |= set(rx.findall(portfix.code_only(txt)))
    return out


# ------------------------------------------------------------------ insertion

def insert_after_last(text, pattern, block):
    """insert block after the statement containing the last match of pattern (statement ends at ';' depth 0)."""
    code = portfix.code_only(text)
    ms = list(re.finditer(pattern, code, re.M))
    if not ms: return None
    i, depth = ms[-1].start(), 0
    while i < len(code):
        ch = code[i]
        if ch in '([{': depth += 1
        elif ch in ')]}': depth -= 1
        elif ch == ';' and depth == 0: break
        i += 1
    nl = code.find('\n', i)
    nl = len(text) if nl < 0 else nl + 1
    return text[:nl] + block + text[nl:]


class Plan:
    def __init__(self, c, tag):
        self.c, self.tag = c, tag
        self.edits = {}   # path -> text
        self.todo, self.done = [], []

    def path(self, *rel):
        for j in self.c.java:
            p = os.path.join(j, 'com', 'simibubi', 'create', *rel)
            if os.path.exists(p): return p
        return None

    def text(self, p):
        if p not in self.edits: self.edits[p] = open(p, encoding='utf8').read()
        return self.edits[p]

    def insert(self, rel, pattern, block, what):
        p = self.path(*rel) if isinstance(rel, tuple) else self.path(rel)
        if not p:
            self.todo.append(f'{what}: {rel} not found'); return
        new = insert_after_last(self.text(p), pattern, block)
        if new is None:
            self.todo.append(f'{what}: no anchor /{pattern}/ in {rel}'); return
        self.edits[p] = new
        self.done.append((self.c.rel(p), what, block.strip('\n')))

    def comment(self, extra=''):
        t = f'// {self.tag}' if self.tag else '//'
        return f'\t{t}{": " + extra if extra else ""}\n' if (self.tag or extra) else ''


# ------------------------------------------------------------------ translators

def snake_to_field(s): return s.upper()


TRANSFORMERS = ''  # Create's foundation/data/BuilderTransformers.java, set by main


def expand_transformers(st):
    """Append the bodies of the BuilderTransformers helpers a Registrate entry uses (.transform(BuilderTransformers.x(...))),
    so addLayer / pickaxeOnly / initialProperties inside them are seen too (tunnels, casings, ...)."""
    if not st or not TRANSFORMERS:
        return st
    extra = []
    for name in set(re.findall(r'\.transform\(\s*BuilderTransformers\.(\w+)\(', st)):
        m = re.search(r'public static [^\n]*?\b' + name + r'\s*\(', TRANSFORMERS)
        if not m:
            continue
        end = TRANSFORMERS.find('\n\t}\n', m.end())
        extra.append(TRANSFORMERS[m.end():end if end > 0 else m.end() + 3000])
    return st + '\n' + '\n'.join(extra) if extra else st


def block_entry(plan, create_text, field, ported_classes):
    st = expand_transformers(statement(create_text, field))
    if not st or 'REGISTRATE' not in st and '.block(' not in st:
        plan.todo.append(f'AllBlocks.{field}: no Registrate entry in Create (helper-made? register by hand)'); return None
    m = re.search(r'\.block\(\s*"(\w+)"\s*,\s*([\w.:]+(?:\([^()]*\))?)', st)
    if not m:
        plan.todo.append(f'AllBlocks.{field}: unparsed entry'); return None
    bid, ctor = m.group(1), m.group(2)
    cls = re.search(r'BlockEntry<([\w.<>]+)>', create_text[max(0, create_text.find(field) - 200):create_text.find(field) + 10])
    cls = cls.group(1) if cls else ctor.split('::')[0]
    if not plan.class_exists(cls.split('<')[0]):
        plan.todo.append(f'AllBlocks.{field} ({bid}): referenced, but {cls} isn\'t ported (port it, or drop the reference)')
        return None
    notes, props = [], ''
    ip = re.search(r'\.initialProperties\(\s*SharedProperties::(\w+)\s*\)', st)
    if ip:
        props = PROP_HELPERS.get(ip.group(1), ip.group(1)) + '(p)'
        notes.append(f'SharedProperties::{ip.group(1)}')
    else:
        ip2 = re.search(r'\.initialProperties\(\s*\(\)\s*->\s*([\w.]+)\s*\)', st)
        props = 'p'
        if ip2: plan.todo.append(f'{bid}: initialProperties({ip2.group(1)}) -> copy its strength / sound / mapColor by hand')
    for pm in re.finditer(r'\.properties\(\s*p\s*->\s*p((?:\s*\.\s*\w+\([^;]*?\))+)\s*\)\s*(?=\.|$)', st, re.S):
        chain = re.sub(r'\s+', ' ', pm.group(1)).replace(' .', '.').strip()
        props += chain
        notes.append(chain.lstrip('.'))
    tools = []
    if 'axeOrPickaxe()' in st: tools = ['axe', 'pickaxe']
    elif 'pickaxeOnly()' in st: tools = ['pickaxe']
    elif 'axeOnly()' in st: tools = ['axe']
    for t in re.findall(r'BlockTags\.MINEABLE_WITH_(\w+)', st): tools.append(t.lower())
    if tools: notes.append(' or '.join(tools))
    layer = re.search(r'addLayer\(\s*\(\)\s*->\s*RenderType::(\w+)', st)
    if layer: notes.append(f'{layer.group(1)} layer (model render_type)')
    impact = re.search(r'CStress\.setImpact\(([\d.]+)\)', st)
    cap = re.search(r'CStress\.setCapacity\(([\d.]+)\)', st)
    if re.search(r'onRegister\((?!movementBehaviour|interactionBehaviour|MovingInteractionBehaviour)', st):
        plan.todo.append(f'{bid}: Create also does .onRegister(...) (not translated)')
    for t in ('tag(AllBlockTags', 'transform(displaySource', 'transform(EncasingRegistry',
              'loot(', 'transform(BuilderTransformers'):
        if t in st: plan.todo.append(f'{bid}: Create also does .{t}... (not translated)')

    # block
    lines = plan.comment('Create: ' + ', '.join(notes))
    lines += (f'\tpublic static final DeferredBlock<{cls}> {field} = BLOCKS.registerBlock("{bid}", {ctor},\n'
              f'\t\tp -> {props});\n\n')
    plan.insert('AllBlocks.java', r'^\s*public static final DeferredBlock<', '\n' + lines.rstrip('\n') + '\n',
                f'block {bid}')

    # item
    im = re.search(r'\.item\(([^()]*(?:\([^()]*\))?[^()]*)\)', st)
    simple = re.search(r'\.(?:item|simpleItem)\(\s*\)', st)
    if im and im.group(1).strip():
        ictor = im.group(1).strip()
        icls = ictor.split('::')[0]
        if not re.fullmatch(r'\w+', icls) or not plan.class_exists(icls):
            plan.todo.append(f'item {bid}: Create uses .item({ictor}); port {icls} then register the item')
            icls = None
        item = (f'\tpublic static final DeferredItem<{icls}> {field} = ITEMS.registerItem("{bid}",\n'
                f'\t\tp -> new {icls}(AllBlocks.{field}.get(), p), p -> p.useBlockDescriptionPrefix());\n') if icls else None
    elif simple:
        item = f'\tpublic static final DeferredItem<BlockItem> {field} = ITEMS.registerSimpleBlockItem(AllBlocks.{field});\n'
    else:
        item = None
    if item:
        plan.insert('AllItems.java', r'^\s*public static final DeferredItem<', plan.comment() + item, f'item {bid}')
        plan.insert('AllCreativeModeTabs.java', r'^\s*output\.accept\(AllItems\.\w+\.get\(\)\);',
                    f'\t\t\toutput.accept(AllItems.{field}.get());{" // " + plan.tag if plan.tag else ""}\n',
                    f'creative tab {bid}')
    # tags
    for t in tools:
        plan.done.append((f'data/minecraft/tags/block/mineable/{t}.json', f'mineable {t}', f'create:{bid}'))
        plan.json_tags.append((t, f'create:{bid}'))
    # stress
    if impact:
        plan.insert(('infrastructure', 'config', 'AllConfigs.java'), r'^\s*DEFAULT_IMPACTS\.put\(',
                    f'\t\tDEFAULT_IMPACTS.put("{bid}", {impact.group(1)}d);{" // " + plan.tag if plan.tag else ""}\n',
                    f'stress impact {bid}')
    if cap:
        plan.insert(('infrastructure', 'config', 'AllConfigs.java'), r'^\s*DEFAULT_CAPACITIES\.put\(',
                    f'\t\tDEFAULT_CAPACITIES.put("{bid}", {cap.group(1)}d);{" // " + plan.tag if plan.tag else ""}\n',
                    f'stress capacity {bid}')
    if layer: plan.layers.append((bid, LAYER.get(layer.group(1), 'minecraft:cutout')))
    return bid


def block_entity_entry(plan, create_bet, field, block_field_known):
    st = statement(create_bet, field)
    if not st:
        plan.todo.append(f'AllBlockEntityTypes.{field}: not in Create'); return
    m = re.search(r'\.blockEntity\(\s*"(\w+)"\s*,\s*([\w.]+)::new', st)
    if not m:
        plan.todo.append(f'AllBlockEntityTypes.{field}: unparsed ({st[:60]})'); return
    beid, cls = m.group(1), m.group(2)
    if not plan.class_exists(cls):
        plan.todo.append(f'AllBlockEntityTypes.{field} ({beid}): {cls} isn\'t ported'); return
    vb = re.search(r'\.validBlocks\(([^)]*)\)', st)
    blocks = re.findall(r'AllBlocks\.(\w+)', vb.group(1)) if vb else []
    keep = [b for b in blocks if block_field_known(b)]
    if len(keep) < len(blocks):
        plan.todo.append(f'{beid}: valid blocks not in the port left out: ' +
                         ', '.join(b for b in blocks if b not in keep))
    if not keep:
        plan.todo.append(f'{beid}: no valid block registered'); return
    valid = ', '.join(f'AllBlocks.{b}.get()' for b in keep)
    block = (plan.comment() +
             f'\tpublic static final Supplier<BlockEntityType<{cls}>> {field} =\n'
             f'\t\tBLOCK_ENTITY_TYPES.register("{beid}", () -> new BlockEntityType<>(\n'
             f'\t\t\t(pos, state) -> new {cls}(AllBlockEntityTypes.{field}.get(), pos, state),\n'
             f'\t\t\tSet.of({valid})));\n')
    plan.insert('AllBlockEntityTypes.java', r'^\s*public static final Supplier<BlockEntityType<', '\n' + block,
                f'block entity {beid}')
    rm = re.search(r'\.renderer\(\s*\(\)\s*->\s*([\w.]+)::new', st)
    if rm:
        r = rm.group(1)
        if plan.class_exists(r):
            plan.insert('CreateClient.java', r'^\s*event\.registerBlockEntityRenderer\(',
                        f'\t\tevent.registerBlockEntityRenderer(AllBlockEntityTypes.{field}.get(), {r}::new);'
                        f'{" // " + plan.tag if plan.tag else ""}\n', f'renderer {r}')
        else:
            plan.todo.append(f'renderer {r}: not ported yet (then: CreateClient.registerBlockEntityRenderer)')
    src = plan.class_source(cls)
    if src and re.search(r'static void registerCapabilities\(', src):
        plan.insert('Create.java', r'^\s*modEventBus\.addListener\(\w+::registerCapabilities\);',
                    f'\t\tmodEventBus.addListener({cls}::registerCapabilities);{" // " + plan.tag if plan.tag else ""}\n',
                    f'capabilities {cls}')


def partial_entry(plan, create_pm, field):
    st = statement(create_pm, field)
    m = re.match(r'block\(\s*"([^"]+)"\s*\)', st or '')
    if not m:
        plan.todo.append(f'AllPartialModels.{field}: Create defines it as {st!r} (add by hand)'); return
    plan.partials.append(f'{field} = block("{m.group(1)}")')


def recipe_type_entry(plan, create_rt, field):
    m = re.search(r'^\s*' + re.escape(field) + r'\(\s*([\w.]+)::new\s*\)', create_rt, re.M)
    if not m:
        plan.todo.append(f'AllRecipeTypes.{field}: Create entry not a plain processing recipe (add by hand)'); return
    cls = m.group(1)
    src = plan.class_source(cls)
    rid = field.lower()
    if src and 'extends StandardProcessingRecipe' in src:
        ser = f'StandardProcessingRecipe.<{cls}>serializer({cls}::new)'
    elif src and 'extends ItemApplicationRecipe' in src:
        ser = f'ItemApplicationRecipe.serializer({cls}::new)'
    else:
        plan.todo.append(f'AllRecipeTypes.{field}: port {cls} first (serializer depends on its base class)'); return
    plan.insert('AllRecipeTypes.java', r'^\s*public static final Entry \w+\s*=',
                plan.comment() + f'\tpublic static final Entry {field} =\n\t\tnew Entry("{rid}", () -> {ser});\n',
                f'recipe type {rid}')
    p = plan.path('Create.java')
    if p:
        t = plan.text(p)
        m2 = re.search(r'(event\.sendRecipes\((?:[^;])*?)\);', t, re.S)
        if m2 and f'AllRecipeTypes.{field}.' not in m2.group(1):
            plan.edits[p] = t[:m2.end(1)] + f', AllRecipeTypes.{field}.getType()' + t[m2.end(1):]
            plan.done.append((plan.c.rel(p), f'recipe sync {rid}', 'event.sendRecipes(..., ' + f'AllRecipeTypes.{field}.getType())'))
    plan.todo.append(f'JEI: a category for {rid} in compat/jei/CreateJEI (owner rule 11), lang create.recipe.{rid}')


def sound_entry(plan, create_se, field):
    st = statement(create_se, field)
    m = re.search(r'create\(\s*"(\w+)"\s*\)', st or '')
    if not m:
        plan.todo.append(f'AllSoundEvents.{field}: unparsed'); return
    sid = m.group(1)
    pe = re.search(r'playExisting\(\s*([\w.]+)\s*,\s*([\d.f]+)\s*,\s*([\d.f]+)\s*\)', st)
    note = f' Create: playExisting({pe.group(1)}, {pe.group(2)}, {pe.group(3)}) (volume / pitch factors)' if pe else ''
    plan.insert('AllSoundEvents.java', r'^\s*public static final DeferredHolder<SoundEvent',
                (f'\t// {plan.tag}:{note}\n' if (plan.tag or note) else '') +
                f'\tpublic static final DeferredHolder<SoundEvent, SoundEvent> {field} = register("{sid}");\n',
                f'sound {sid}')
    plan.sounds.append(sid)



# ------------------------------------------------------------------ config values

def camel_to_const(n): return re.sub(r'(?<=[a-z0-9])([A-Z])', r'_\1', n).upper()


def config_entry(plan, cfg_dir, name):
    """AllConfigs.<name>() missing: the value from Create's C* config class -> ModConfigSpec field + accessor."""
    for f in sorted(os.listdir(cfg_dir)) if os.path.isdir(cfg_dir) else ():
        t = open(os.path.join(cfg_dir, f), encoding='utf8').read()
        m = re.search(r'public final Config(\w+)\s+' + re.escape(name) + r'\s*=\s*([bife])\(', t)
        if not m: continue
        import render_port
        args, _ = render_port.split_args(t, m.end() - 1)
        kind = m.group(2)
        si = next((i for i, a in enumerate(args) if a.startswith('"')), None)
        if si is None: break
        key, nums = args[si].strip('"'), args[:si]
        cm = re.search(r'static String\s+' + re.escape(name) + r'\s*=\s*((?:\s*"(?:[^"\\]|\\.)*"\s*\+?)+);', t)
        comment = ''.join(re.findall(r'"((?:[^"\\]|\\.)*)"', cm.group(1))) if cm else key
        section = f[1:-5].lower()
        const = camel_to_const(name)
        if kind == 'b':
            decl, typ, acc_t, acc = f'.define("{key}", {nums[0]})', 'BooleanValue', 'boolean', f'get({const})'
        elif kind == 'i':
            lo = nums[1] if len(nums) > 1 else 'Integer.MIN_VALUE'
            hi = nums[2] if len(nums) > 2 else 'Integer.MAX_VALUE'
            decl, typ, acc_t, acc = f'.defineInRange("{key}", {nums[0]}, {lo}, {hi})', 'IntValue', 'int', f'get({const})'
        elif kind == 'f':
            fl = lambda x: re.sub(r'[fF]$', '', x)
            lo = fl(nums[1]) if len(nums) > 1 else '-Double.MAX_VALUE'
            hi = fl(nums[2]) if len(nums) > 2 else 'Double.MAX_VALUE'
            decl, typ, acc_t, acc = (f'.defineInRange("{key}", {fl(nums[0])}d, {lo}, {hi})', 'DoubleValue', 'float',
                                     f'get({const}).floatValue()')
        else:
            plan.todo.append(f'config {name}: enum value (ConfigEnum), add by hand'); return
        field = (plan.comment(f'Create: {f[:-5]}.{name}') +
                 f'\tpublic static final ModConfigSpec.{typ} {const} = BUILDER\n'
                 f'\t\t.comment("{comment}")\n\t\t{decl};\n')
        p = plan.path('infrastructure', 'config', 'AllConfigs.java')
        if not p: plan.todo.append('AllConfigs.java not found'); return
        txt = plan.text(p)
        code = portfix.code_only(txt)
        ps = re.search(r'BUILDER\.push\("' + section + r'"\)', txt)
        if not ps:
            plan.todo.append(f'config {name}: no "{section}" section in AllConfigs (Create {f[:-5]}); add the section'); return
        depth, end = 1, None
        for mm in re.finditer(r'BUILDER\.(push|pop)\(', code[ps.end():]):
            depth += 1 if mm.group(1) == 'push' else -1
            if depth == 0: end = ps.end() + mm.start(); break
        region = code[ps.end():end]
        last = list(re.finditer(r'public static final ModConfigSpec\.\w+(?:<[^>]*>)?\s+\w+\s*=\s*BUILDER[^;]*;', region, re.S))
        at = ps.end() + (last[-1].end() if last else 0)
        if not last:
            sb = code.rfind('static {', 0, end)
            at = sb if sb > ps.end() else end
            txt = txt[:at] + field.lstrip('\t') + '\n\t' + txt[at:]
        else:
            nl = txt.find('\n', at) + 1
            txt = txt[:nl] + field + txt[nl:]
        acc_m = list(re.finditer(r'^\tpublic static (?:boolean|int|double|float) \w+\(\)\s*\{', portfix.code_only(txt), re.M))
        accessor = f'\n\tpublic static {acc_t} {name}() {{\n\t\treturn {acc};\n\t}}\n'
        if acc_m:
            e = portfix.match_brace(portfix.code_only(txt), acc_m[-1].end() - 1)
            nl = txt.find('\n', e) + 1
            txt = txt[:nl] + accessor + txt[nl:]
        plan.edits[p] = txt
        plan.done.append((plan.c.rel(p), f'config {section}.{key}', field.strip()))
        return
    plan.todo.append(f'AllConfigs.{name}(): not found in Create\'s config classes')


# ------------------------------------------------------------------ packets

def packet_entries(plan):
    """payloads converted by `port` (static handle(packet, IPayloadContext)) missing from AllPackets.register."""
    ap = plan.path('foundation', 'networking', 'AllPackets.java')
    if not ap: return
    reg = plan.text(ap)
    for root in plan.c.java:
        for dp, _, fs in os.walk(root):
            for f in fs:
                if not f.endswith('.java'): continue
                t = portfix.code_only(open(os.path.join(dp, f), encoding='utf8', errors='replace').read())
                for m in re.finditer(r'public static void handle\((\w+) packet, IPayloadContext context\)\s*\{\s*'
                                     r'packet\.handle\(\((ServerPlayer|LocalPlayer)\) context\.player\(\)\);', t):
                    name = m.group(1)
                    ref = name if name == f[:-5] else f'{f[:-5]}.{name}'
                    if re.search(r'\b' + re.escape(ref) + r'\.TYPE\b', reg): continue
                    side = 'playToServer' if m.group(2) == 'ServerPlayer' else 'playToClient'
                    line = f'\t\tregistrar.{side}({ref}.TYPE, {ref}.STREAM_CODEC, {ref}::handle);' + \
                           (f' // {plan.tag}' if plan.tag else '') + '\n'
                    plan.insert(('foundation', 'networking', 'AllPackets.java'), r'^\s*registrar\.play\w+\(', line,
                                f'packet {ref}')
                    reg = plan.text(ap)

# ------------------------------------------------------------------ driver

def run(c, idx, args):
    plan = Plan(c, args.tag or '')
    plan.json_tags, plan.layers, plan.partials, plan.sounds = [], [], [], []
    cj = os.path.join(c.ref_java[0], 'com', 'simibubi', 'create')
    create = {k: open(os.path.join(cj, v), encoding='utf8').read() for k, v in REG_FILES.items()
              if os.path.exists(os.path.join(cj, v))}
    global TRANSFORMERS
    bt = os.path.join(cj, 'foundation', 'data', 'BuilderTransformers.java')
    TRANSFORMERS = open(bt, encoding='utf8').read() if os.path.exists(bt) else ''
    port = {k: plan.text(plan.path(v)) for k, v in REG_FILES.items() if plan.path(v)}
    have = {k: defined_fields(v) for k, v in port.items()}

    def class_source(simple):
        for f in idx.simple.get(simple.rpartition('.')[2], ()):
            fi = next((x for x in idx.files.values() if any(t['fqn'] == f for t in x['types'])), None)
            if fi and fi['path'].startswith(tuple(os.path.realpath(j) for j in c.java)):
                return open(fi['path'], encoding='utf8').read()
        for j in c.java:
            for dp, _, fs in os.walk(j):
                if simple + '.java' in fs: return open(os.path.join(dp, simple + '.java'), encoding='utf8').read()
        return None
    plan.class_source = class_source
    plan.class_exists = lambda s: class_source(s) is not None

    want = {k: (referenced(c.java, k) - have.get(k, set())) for k in REG_FILES}
    # explicit ids / fields
    for x in args.ids:
        f = x.upper() if re.fullmatch(r'[a-z0-9_]+', x) else x
        want['AllBlocks'].add(f)
    # a block pulls its item and block entity
    for b in sorted(want['AllBlocks']):
        if b not in have.get('AllItems', set()): want['AllItems'].add(b)
        for be_field in re.findall(r'public static final BlockEntityEntry<[\w.<>]+>\s+(\w+)\s*=', create.get('AllBlockEntityTypes', '')):
            st = statement(create['AllBlockEntityTypes'], be_field) or ''
            if re.search(r'AllBlocks\.' + b + r'\b', st) and be_field not in have.get('AllBlockEntityTypes', set()):
                want['AllBlockEntityTypes'].add(be_field)

    registered_blocks = set()
    for b in sorted(want['AllBlocks']):
        if block_entry(plan, create.get('AllBlocks', ''), b, None): registered_blocks.add(b)
    known = lambda b: b in have.get('AllBlocks', set()) or b in registered_blocks
    for be in sorted(want['AllBlockEntityTypes']):
        block_entity_entry(plan, create.get('AllBlockEntityTypes', ''), be, known)
    for it in sorted(want['AllItems'] - want['AllBlocks'] - registered_blocks):
        plan.todo.append(f'AllItems.{it}: plain item, port by hand (ITEMS.registerItem)')
    for p in sorted(want['AllPartialModels']):
        partial_entry(plan, create.get('AllPartialModels', ''), p)
    if plan.partials:
        block = plan.comment() + '\tpublic static final Partial ' + ',\n\t\t'.join(plan.partials) + ';\n'
        plan.insert('AllPartialModels.java', r'^\s*public static final (?:Partial|DirectionalPartial)\b', '\n' + block,
                    'partials ' + ', '.join(x.split(' =')[0] for x in plan.partials))
    for r in sorted(want['AllRecipeTypes']):
        recipe_type_entry(plan, create.get('AllRecipeTypes', ''), r)
    for s in sorted(want['AllSoundEvents']):
        sound_entry(plan, create.get('AllSoundEvents', ''), s)
    packet_entries(plan)
    cfgp = plan.path('infrastructure', 'config', 'AllConfigs.java')
    if cfgp:
        have_cfg = set(re.findall(r'public static \w+ (\w+)\(\)', plan.text(cfgp)))
        used_cfg = set()
        for root in c.java:
            for dp, _, fs in os.walk(root):
                for f in fs:
                    if f.endswith('.java') and f != 'AllConfigs.java':
                        used_cfg |= set(re.findall(r'\bAllConfigs\.(\w+)\(\)', portfix.code_only(
                            open(os.path.join(dp, f), encoding='utf8', errors='replace').read())))
        for name in sorted(used_cfg - have_cfg - {'server', 'client', 'common'}):
            config_entry(plan, os.path.join(c.ref_java[0], 'com', 'simibubi', 'create', 'infrastructure', 'config'), name)

    # report
    for f, what, body in plan.done:
        print(f'+ {f}: {what}')
        if args.verbose:
            for l in body.split('\n'): print('    ' + l)
    for bid, rt in plan.layers: print(f'+ models of {bid}: "render_type": "{rt}"')
    for s in plan.sounds: print(f'+ sounds.json / .ogg / subtitle: port-assets --sound {s}')
    for t in plan.todo: print(f'TODO {t}')
    if not args.apply:
        print('# dry run: --apply writes it')
        return plan
    for p, t in plan.edits.items():
        pm = re.search(r'^package\s+([\w.]+);', t, re.M)
        t, _ = portfix.auto_imports(t, idx, pm.group(1) if pm else '')
        open(p, 'w', encoding='utf8').write(t)
    for tool, val in plan.json_tags:
        for r in c.res:
            tp = os.path.join(r, 'data', 'minecraft', 'tags', 'block', 'mineable', tool + '.json')
            if os.path.exists(tp):
                d = json.load(open(tp))
                if val not in d['values']:
                    d['values'].append(val)
                    open(tp, 'w').write(json.dumps(d, indent=2) + '\n')
                break
    for bid, rt in plan.layers:
        set_render_type(c, bid, rt)
    print(f'# applied: {len(plan.edits)} java file(s)')
    return plan


def set_render_type(c, bid, rt):
    for r in c.res:
        bs = os.path.join(r, 'assets', c.namespace, 'blockstates', bid + '.json')
        if not os.path.exists(bs): continue
        models = set(re.findall(r'"model"\s*:\s*"([\w:/]+)"', open(bs).read()))
        it = os.path.join(r, 'assets', c.namespace, 'items', bid + '.json')
        if os.path.exists(it): models |= set(re.findall(r'"model"\s*:\s*"([\w:/]+)"', open(it).read()))
        for mid in models:
            ns, _, path = mid.partition(':') if ':' in mid else ('minecraft', '', mid)
            if ns != c.namespace: continue
            mp = os.path.join(r, 'assets', ns, 'models', path + '.json')
            if not os.path.exists(mp): continue
            txt = open(mp).read()
            if '"render_type"' in txt: continue
            txt = re.sub(r'^\{', '{\n\t"render_type": "' + rt + '",', txt, count=1)
            open(mp, 'w').write(txt)
