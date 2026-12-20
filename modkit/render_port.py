"""Renderer drafts for 26.1.2: Create's `renderSafe(be, pt, ms, buffer, light, overlay)` renderers -> extract / state /
submit, run by `modkit port` after migrate + xform.

The draft keeps Create's body: `submit` starts with local aliases (`be = state.be`, `partialTicks`, `light`,
`overlay`) and the collector takes the old buffer parameter's name, so the old statements stay valid; the old API calls
inside are rewritten (table below, mined from the 1.21.1 -> 26.1.2 ports of Mekanism, AE2 and Sophisticated Storage /
Backpacks, plus the port's own renderers):

  SafeBlockEntityRenderer / SmartBlockEntityRenderer   -> implements BlockEntityRenderer<BE, X.State>
  KineticBlockEntityRenderer / ShaftRenderer           -> port KineticBlockEntityRenderer (State extends KineticRenderState)
  super.renderSafe(...)                                -> super.submit(...) (kinetic) / filter slots (smart)
  X.renderInto(ms, buffer.getBuffer(RenderType.y()))   -> X.submit(ms, collector[, sheet])
  CachedBuffers.partialFacing(p, state)                -> partialFacing(p, state, state.getValue(FACING))
  CachedBuffers.block(KINETIC_BLOCK, state)            -> CachedBuffers.block(state)
  renderRotatingBuffer(be, b, ms, vc, light)           -> renderRotatingBuffer(be, b, ms, collector, light, partialTicks)
  itemRenderer.render(...) / renderStatic(...)         -> ItemStackRenderState (itemModelResolver) + submit
  FilteringRenderer.renderOnBlockEntity(...)           -> FilteringRenderer.Slots (extract + submit)
  TransformStack.of(ms).nudge(n)                       -> nudge(ms, n) helper
  RenderType.cutout*/solid/translucent()               -> Sheets.*BlockSheet()
  VisualizationManager.supportsVisualization(..)       -> removed (BER-only draft; put it back if you add a visual)
  BE.createRenderBoundingBox()                         -> getRenderBoundingBox(be) (from the reference BE)

The state keeps a reference to the block entity so the draft compiles and behaves as before; moving the reads into
fields filled in extractRenderState is the remaining hand step (listed as a REVIEW line).
"""
import os
import re

import portfix

BASES = ('SafeBlockEntityRenderer', 'SmartBlockEntityRenderer', 'KineticBlockEntityRenderer', 'ShaftRenderer')
HEADER = re.compile(r'(?P<pre>\bclass\s+(?P<cls>\w+)(?P<gen><[^{]*?>)?\s+)(?P<rel>extends\s+(?P<base>' + '|'.join(BASES)
                    + r')\s*<(?P<be>[^>]+(?:<[^>]*>)?)>|implements\s+BlockEntityRenderer<(?P<be2>[^,>]+)>)')
RENDER = re.compile(r'(?:@Override\s*)?(?:protected|public)\s+void\s+(?:renderSafe|render)\(\s*(?P<bet>[\w.<>]+)\s+(?P<be>\w+)\s*,'
                    r'\s*float\s+(?P<pt>\w+)\s*,\s*PoseStack\s+(?P<ms>\w+)\s*,\s*MultiBufferSource\s+(?P<buf>\w+)\s*,'
                    r'\s*int\s+(?P<light>\w+)\s*,\s*int\s+(?P<overlay>\w+)\s*\)\s*\{', re.S)
SHEETS = {'cutoutMipped': 'cutoutBlockSheet', 'cutout': 'cutoutBlockSheet', 'solid': 'solidBlockSheet',
          'translucent': 'translucentBlockSheet', 'translucentMovingBlock': 'translucentBlockSheet'}


def is_renderer(text):
    if 'SubmitNodeCollector' in text: return False
    return bool(HEADER.search(text)) and bool(RENDER.search(text))


def split_args(s, start):
    """args of the call whose '(' is at s[start]; returns (list of arg strings, index after ')')."""
    depth, cur, args, i = 0, [], [], start
    while i < len(s):
        ch = s[i]
        if ch in '([{<' and not (ch == '<' and not re.match(r'<\s*[A-Z?]', s[i:])):
            depth += 1
            if depth > 1 or ch != '(':
                cur.append(ch)
        elif ch in ')]}' or (ch == '>' and depth > 1 and cur and '<' in ''.join(cur)):
            depth -= 1
            if depth == 0: args.append(''.join(cur).strip()); return [a for a in args if a != ''], i + 1
            cur.append(ch)
        elif ch == ',' and depth == 1:
            args.append(''.join(cur).strip()); cur = []
        else:
            cur.append(ch)
        i += 1
    return None, i


def rewrite_calls(text, pattern, fn):
    """replace every call matching pattern (ending at its '(') by fn(args) -> str or None (keep)."""
    out, pos = [], 0
    for m in re.finditer(pattern, text):
        if m.start() < pos: continue
        args, end = split_args(text, m.end() - 1)
        if args is None: continue
        rep = fn(m, args)
        if rep is None: continue
        out.append(text[pos:m.start()]); out.append(rep); pos = end
    out.append(text[pos:])
    return ''.join(out)


def ref_bounding_box(be_type, ref_roots):
    simple = be_type.split('<')[0].rpartition('.')[2]
    for r in ref_roots:
        for dp, _, fs in os.walk(r):
            if simple + '.java' in fs:
                t = open(os.path.join(dp, simple + '.java'), encoding='utf8', errors='replace').read()
                m = re.search(r'AABB\s+createRenderBoundingBox\(\)\s*\{', t)
                if not m: return None
                code = portfix.code_only(t)
                end = portfix.match_brace(code, m.end() - 1)
                return t[m.end():end - 1]
    return None


def convert(text, idx=None, ref_roots=()):
    notes = []
    h = HEADER.search(text)
    r = RENDER.search(text)
    if not h or not r: return text, notes
    cls, base = h.group('cls'), h.group('base') or 'BlockEntityRenderer'
    be_t = (h.group('be') or h.group('be2')).strip()
    kinetic = base in ('KineticBlockEntityRenderer', 'ShaftRenderer')
    smart = base == 'SmartBlockEntityRenderer'
    gen = h.group('gen') or ''
    bound = re.search(r'\b' + re.escape(be_t) + r'\s+extends\s+([\w.]+(?:<[^>]*>)?)', gen)
    state_be = bound.group(1) if bound else be_t           # type usable inside the static State class
    n = dict(be=r.group('be'), pt=r.group('pt'), ms=r.group('ms'), buf=r.group('buf'), light=r.group('light'),
             overlay=r.group('overlay'), bet=r.group('bet'))

    # --- render method -> submit
    st_param = 'kineticState' if kinetic else 'state'
    sig = (f'@Override\n\tpublic void submit({"KineticRenderState" if kinetic else "State"} {st_param}, PoseStack {n["ms"]}, '
           f'SubmitNodeCollector {n["buf"]}, CameraRenderState camera) {{\n')
    if kinetic: sig += f'\t\tState state = (State) {st_param};\n'
    sig += (f'\t\t{n["bet"]} {n["be"]} = state.be;\n\t\tif ({n["be"]} == null)\n\t\t\treturn;\n'
            f'\t\tfloat {n["pt"]} = state.partialTicks;\n\t\tint {n["light"]} = state.lightCoords;\n'
            f'\t\tint {n["overlay"]} = OverlayTexture.NO_OVERLAY;\n')
    if not kinetic and n['bet'] != state_be and n['bet'] == be_t and bound:
        sig = sig.replace(f'{n["bet"]} {n["be"]} = state.be;', f'@SuppressWarnings("unchecked")\n\t\t{n["bet"]} {n["be"]} = ({n["bet"]}) state.be;')
    text = text[:r.start()] + sig + text[r.end():]

    # --- super.renderSafe
    def sup(m, args):
        if kinetic: return f'super.submit({st_param}, {n["ms"]}, {n["buf"]}, camera)'
        if smart: return f'state.filter.submit({n["ms"]}, {n["buf"]}, {n["light"]})'
        return None
    text = rewrite_calls(text, r'super\.renderSafe\(', sup)

    # --- buffers
    text = re.sub(r'\bMultiBufferSource\s+(\w+)', r'SubmitNodeCollector \1', text)
    vcs = {}
    def vc_decl(m):
        vcs[m.group(1)] = (m.group(2), m.group(3)); return ''
    text = re.sub(r'^[ \t]*VertexConsumer\s+(\w+)\s*=\s*(\w+)\s*\.\s*getBuffer\(\s*RenderType\.(\w+)\(\)\s*\);[ \t]*\n', vc_decl,
                  text, flags=re.M)

    def sheet_arg(rt):
        s = SHEETS.get(rt)
        if s is None: notes.append(f'REVIEW render type RenderType.{rt}: pick a Sheets / RenderTypes equivalent')
        return '' if s in (None, 'cutoutBlockSheet') else f', Sheets.{s}()'

    def render_into(m, args):
        if len(args) != 2: return None
        ms, tgt = args
        g = re.fullmatch(r'(\w+)\s*\.\s*getBuffer\(\s*RenderType\.(\w+)\(\)\s*\)', tgt)
        if g: return f'.submit({ms}, {g.group(1)}{sheet_arg(g.group(2))})'
        if tgt in vcs: return f'.submit({ms}, {vcs[tgt][0]}{sheet_arg(vcs[tgt][1])})'
        return None
    text = rewrite_calls(text, r'\.\s*renderInto\(', render_into)

    def rot_buf(m, args):
        if len(args) != 5: return None
        tgt = args[3]
        g = re.fullmatch(r'(\w+)\s*\.\s*getBuffer\([^)]*\)\s*\)?', tgt)
        col = g.group(1) if g else (vcs[tgt][0] if tgt in vcs else None)
        if not col: return None
        return f'{m.group(0)[:-1]}({args[0]}, {args[1]}, {args[2]}, {col}, {args[4]}, {n["pt"]})'
    text = rewrite_calls(text, r'\b(?:KineticBlockEntityRenderer\.)?renderRotatingBuffer\(', rot_buf)
    text = rewrite_calls(text, r'\b(?:KineticBlockEntityRenderer\.)?standardKineticRotationTransform\(',
                         lambda m, a: f'{m.group(0)[:-1]}({", ".join(a)}, {n["pt"]})' if len(a) == 3 else None)
    text = rewrite_calls(text, r'\bCachedBuffers\.partialFacing\(',
                         lambda m, a: f'CachedBuffers.partialFacing({a[0]}, {a[1]}, {a[1]}.getValue(BlockStateProperties.FACING))'
                         if len(a) == 2 else None)
    text = rewrite_calls(text, r'\bCachedBuffers\.block\(', lambda m, a: f'CachedBuffers.block({a[1]})' if len(a) == 2 else None)
    for rt, sheet in SHEETS.items():
        text = re.sub(r'\bRenderType\.' + rt + r'\(\)', f'Sheets.{sheet}()', text)
    text = re.sub(r'^[ \t]*if\s*\(\s*VisualizationManager\.supportsVisualization\([^;]*?\)\s*\)\s*\n?\s*return;[ \t]*\n', '',
                  text, flags=re.M)
    text = re.sub(r'VisualizationManager\.supportsVisualization\([^()]*(?:\([^()]*\))?[^()]*\)', 'false', text)
    text = re.sub(r'\bPartialModel\b', 'Partial', text)

    # --- items
    items = False
    # an ItemRenderer kept in a field (`this.items = context.getItemRenderer()`): drop it, its calls become submitItem
    for fld in re.findall(r'^[ \t]*(?:private |protected |public )?(?:final )?ItemRenderer\s+(\w+)\s*;[ \t]*\n', text, re.M):
        text = re.sub(r'^[ \t]*(?:private |protected |public )?(?:final )?ItemRenderer\s+' + fld + r'\s*;[ \t]*\n\n?', '', text, flags=re.M)
        text = re.sub(r'^[ \t]*(?:this\.)?' + fld + r'\s*=\s*\w+\s*\.\s*getItemRenderer\(\)\s*;[ \t]*\n', '', text, flags=re.M)
        text = re.sub(r'\b' + fld + r'\s*\.\s*renderStatic\(', 'submitItem(', text)
        items = True
    if re.search(r'getItemRenderer\(\)', text):
        text = re.sub(r'^[ \t]*ItemRenderer\s+\w+\s*=\s*Minecraft\.getInstance\(\)\s*\.\s*getItemRenderer\(\);[ \t]*\n', '',
                      text, flags=re.M)
        def get_model(m):
            return f'ItemStackRenderState {m.group(1)} = resolveItem({m.group(2)}, ItemDisplayContext.FIXED, {m.group(3)});'
        models = re.findall(r'BakedModel\s+(\w+)\s*=', text)
        text = re.sub(r'BakedModel\s+(\w+)\s*=\s*\w+\s*\.\s*getModel\(\s*(\w+)\s*,\s*([^,]+?)\s*,[^;]*\);', get_model, text)
        for mv in models:
            text = re.sub(r'\b' + mv + r'\s*\.\s*isGui3d\(\)', f'{mv}.usesBlockLight()', text)
            text = rewrite_calls(text, r'\b\w+\s*\.\s*render\(',
                                 lambda m, a, mv=mv: f'{mv}.submit({a[3]}, {a[4]}, {a[5]}, {a[6]}, 0)'
                                 if len(a) == 8 and a[7] == mv else None)
        text = re.sub(r'(?:Minecraft\.getInstance\(\)\s*\.\s*getItemRenderer\(\)|\b\w*[iI]temRenderer\b)\s*\.\s*renderStatic\(',
                      'submitItem(', text)
        items = True
    if items:
        notes.append('items: ItemStackRenderState via resolveItem / submitItem (resolved at submit; move to extract to finish)')
    filt = 'FilteringRenderer.renderOnBlockEntity' in text or smart
    text = rewrite_calls(text, r'\bFilteringRenderer\.renderOnBlockEntity\(',
                         lambda m, a: f'state.filter.submit({a[2]}, {a[3]}, {a[4]})' if len(a) == 6 else None)
    nudge = False
    if re.search(r'TransformStack\.of\(\w+\)\s*\.\s*nudge\(', text):
        text = re.sub(r'TransformStack\.of\((\w+)\)\s*\.\s*nudge\(([^()]*(?:\([^()]*\))?[^()]*)\)', r'nudge(\1, \2)', text)
        nudge = True
    text = re.sub(r'shouldRenderOffScreen\(\s*[\w.<>]+\s+\w+\s*\)', 'shouldRenderOffScreen()', text)
    if 'TransformStack' in text: notes.append('REVIEW TransformStack: plain PoseStack calls (mulPose(Axis.YP.rotationDegrees(..)), translate)')
    if 'drawInBatch' in text: notes.append('REVIEW font.drawInBatch -> collector.submitText(ms, x, y, text.getVisualOrderText(), shadow, mode, light, color, bg, 0)')
    if re.search(r'\.getBuffer\(', text): notes.append('REVIEW buffer.getBuffer(..) -> collector.submitCustomGeometry(ms, renderType, (pose, vc) -> {...})')
    if 'getRotatedModel' in text and kinetic:
        notes.append('REVIEW getRotatedModel: port KineticBlockEntityRenderer draws getRenderedBlockState(be) or the parts set in extractModel (see MechanicalPressRenderer)')

    # --- header + members
    if kinetic:
        text = text[:h.start('rel')] + f'extends KineticBlockEntityRenderer<{be_t}>' + text[h.end('rel'):]
    else:
        text = text[:h.start('rel')] + f'implements BlockEntityRenderer<{be_t}, {cls}.State>' + text[h.end('rel'):]
    h = HEADER.search(text) or re.search(r'\bclass\s+' + cls + r'\b[^{]*', text)
    open_brace = text.index('{', h.end() if hasattr(h, 'end') else 0)
    resolver = items or filt
    mem = '\n'
    if resolver: mem += '\tprivate final ItemModelResolver itemModelResolver;\n\n'
    mem += ('\t/** Render state. modkit port draft: the block entity is kept so the converted body runs as before; move what\n'
            '\t * submit reads into fields filled in extractRenderState to finish the 26.1.2 split. */\n'
            f'\tpublic static class State extends {"KineticRenderState" if kinetic else "BlockEntityRenderState"} {{\n'
            f'\t\tpublic @Nullable {state_be} be;\n\t\tpublic float partialTicks;\n')
    if filt: mem += '\t\tpublic final FilteringRenderer.Slots filter = new FilteringRenderer.Slots();\n'
    mem += '\t}\n\n'
    rs = 'KineticRenderState' if kinetic else 'State'
    mem += f'\t@Override\n\tpublic {rs} createRenderState() {{\n\t\treturn new State();\n\t}}\n\n'
    mem += (f'\t@Override\n\tpublic void extractRenderState({be_t} be, {rs} renderState, float partialTicks, Vec3 cameraPosition,\n'
            f'\t\tModelFeatureRenderer.@Nullable CrumblingOverlay breakProgress) {{\n')
    mem += ('\t\tsuper' if kinetic else '\t\tBlockEntityRenderer.super') + \
           '.extractRenderState(be, renderState, partialTicks, cameraPosition, breakProgress);\n'
    mem += '\t\tState state = (State) renderState;\n' if kinetic else '\t\tState state = renderState;\n'
    mem += '\t\tstate.be = be;\n\t\tstate.partialTicks = partialTicks;\n'
    if filt: mem += '\t\tstate.filter.extract(be, itemModelResolver, cameraPosition);\n'
    mem += '\t}\n'
    bb = ref_bounding_box(be_t if not bound else state_be, ref_roots) if 'getRenderBoundingBox' not in text else None
    if bb:
        body = re.sub(r'\bgetBlockPos\(\)|\bworldPosition\b', 'be.getBlockPos()', bb)
        body = re.sub(r'(?<![\w.])(getBlockState\(\)|getLevel\(\))', r'be.\1', body)
        mem += f'\n\t/** Create: the block entity\'s createRenderBoundingBox. */\n\t@Override\n\tpublic AABB getRenderBoundingBox({be_t} be) {{{body}}}\n'
        notes.append('render bounding box from the block entity')
    if base == 'ShaftRenderer' and 'getRenderedBlockState' not in text:
        mem += (f'\n\t/** Create: ShaftRenderer draws the shaft along the rotation axis. */\n\t@Override\n'
                f'\tprotected BlockState getRenderedBlockState({be_t} be) {{\n\t\treturn shaft(getRotationAxisOf(be));\n\t}}\n')
    text = text[:open_brace + 1] + mem + text[open_brace + 1:]

    # ctor: context.itemModelResolver()
    if resolver:
        cm = re.search(r'public\s+' + cls + r'\s*\(\s*BlockEntityRendererProvider\.Context\s+(\w+)\s*\)\s*\{', text)
        if cm:
            body_start = cm.end()
            sm = re.match(r'\s*super\([^;]*\);', text[body_start:])
            at = body_start + (sm.end() if sm else 0)
            closing = re.match(r'\s*\}', text[at:])
            text = (text[:at] + f'\n\t\tthis.itemModelResolver = {cm.group(1)}.itemModelResolver();'
                    + ('\n\t' if closing and text[at:at + closing.end()].count('\n') == 0 else '') + text[at:])
        else:
            notes.append('REVIEW constructor: set itemModelResolver = context.itemModelResolver()')

    helpers = ''
    if items:
        helpers += ('\n\tprivate ItemStackRenderState resolveItem(ItemStack stack, ItemDisplayContext context, @Nullable Level level) {\n'
                    '\t\tItemStackRenderState item = new ItemStackRenderState();\n'
                    '\t\titemModelResolver.updateForTopItem(item, stack, context, level, null, 0);\n\t\treturn item;\n\t}\n'
                    '\n\tprivate void submitItem(ItemStack stack, ItemDisplayContext context, int light, int overlay, PoseStack ms,\n'
                    '\t\tSubmitNodeCollector collector, @Nullable Level level, int seed) {\n'
                    '\t\tItemStackRenderState item = new ItemStackRenderState();\n'
                    '\t\titemModelResolver.updateForTopItem(item, stack, context, level, null, seed);\n'
                    '\t\titem.submit(ms, collector, light, overlay, 0);\n\t}\n')
    if nudge:
        helpers += ('\n\t/** Flywheel\'s TransformStack.nudge (same numbers as SuperByteBuffer.nudge). */\n'
                    '\tprivate static void nudge(PoseStack ms, int id) {\n'
                    '\t\tlong randomBits = (long) id * 31L * 493286711L;\n'
                    '\t\trandomBits = randomBits * randomBits * 4392167121L + randomBits * 98761L;\n'
                    '\t\tfloat xNudge = (((float) (randomBits >> 16 & 7L) + 0.5F) / 8.0F - 0.5F) * 0.004F;\n'
                    '\t\tfloat yNudge = (((float) (randomBits >> 20 & 7L) + 0.5F) / 8.0F - 0.5F) * 0.004F;\n'
                    '\t\tfloat zNudge = (((float) (randomBits >> 24 & 7L) + 0.5F) / 8.0F - 0.5F) * 0.004F;\n'
                    '\t\tms.translate(xNudge, yNudge, zNudge);\n\t}\n')
    if helpers:
        end = text.rstrip().rfind('}')
        text = text[:end] + helpers + '\n' + text[end:]

    # imports the generic auto-import can't pick (nested / ambiguous)
    need = []
    if '@Nullable' in text and 'import org.jspecify.annotations.Nullable;' not in text:
        need.append('org.jspecify.annotations.Nullable')
    if re.search(r'\bPartial\b', text) and 'AllPartialModels.Partial;' not in text:
        need.append('com.simibubi.create.AllPartialModels.Partial')
    if need:
        m = list(re.finditer(r'^import [^\n]*\n', text, re.M))
        pos = m[-1].end() if m else 0
        text = text[:pos] + ''.join(f'import {x};\n' for x in need) + text[pos:]
    text = drop_unused_imports(text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    notes.append(f'renderer -> extract / state / submit ({base})')
    notes.append('REVIEW render state: state.be is kept for the converted body; extract the values submit reads')
    return text, notes


def drop_unused_imports(text):
    code = portfix.code_only(text)
    body = re.sub(r'^(?:package|import)[^\n]*\n', '', code, flags=re.M)
    def keep(m):
        if m.group(1) or m.group(3): return m.group(0)
        simple = m.group(2).rpartition('.')[2]
        return m.group(0) if re.search(r'\b' + re.escape(simple) + r'\b', body) else ''
    return re.sub(r'^import\s+(static\s+)?([\w.]+?)(\.\*)?;[ \t]*\n', keep, text, flags=re.M)
