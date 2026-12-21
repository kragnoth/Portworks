"""Structural fixers: rewrites the API map can't express member by member, applied by convert.py after the map edits.

Each fixer takes the file text and returns (text, notes). Notes become `// PORT?` lines in the report. Fixers only
touch code they recognise exactly; anything else is left for the LLM pass.

recipe_26_1   classes implementing Recipe<...> (1.21.1 -> 26.1.2):
              assemble(in, HolderLookup.Provider) -> assemble(in); getSerializer()/getType() return the concrete
              generic types; canCraftInDimensions / getResultItem / getIngredients lose @Override (no longer on
              Recipe; kept for callers); placementInfo / recipeBookCategory / showNotification / group added when
              missing; anonymous RecipeSerializer -> new RecipeSerializer<>(codec, streamCodec) (it's a record now).

libmoves_26_1 Catnip / Ponder / Flywheel classes that moved package in their 26.1.2 builds (convert/libmoves.json,
              built from the jars by libmoves.py): imports and qualified names.
screen_input_26_1  Screen / AbstractContainerScreen code: mouse and key handlers take MouseButtonEvent / KeyEvent
              (old parameter names kept as locals), hasShiftDown/hasControlDown/hasAltDown live on Minecraft,
              pose() is a 2D Matrix3x2fStack (pushMatrix/popMatrix, 2-arg translate/scale, z translates dropped),
              renderSlotHighlight -> fill, renderOutline/renderItemDecorations/drawCenteredString renamed.
registration_ids_26_1  DeferredRegister.register("id", () -> new X(new Item.Properties()...)) -> registerItem /
              registerBlock with the properties passed in (26.1 needs the id inside the properties).
jade_split_26_1  Jade (1.21.6+) refuses a data provider that is also a component provider: a class implementing both
              keeps appendServerData, its appendTooltip moves to a nested Client enum with the same uid, and the
              plugin registers Client.INSTANCE as the component.
be_save_26_1  BlockEntity saveAdditional/loadAdditional(CompoundTag, HolderLookup.Provider) -> (ValueOutput) /
              (ValueInput), removeComponentsFromTag(CompoundTag) -> (ValueOutput); in those bodies the plain
              put*/get* calls map one to one (getX(k) -> getXOr(k, default), remove -> discard). Anything else on
              the tag (compounds, lists, contains, the registries parameter) is flagged.
ponder_26_1   notes only: a Ponder tag icon from .item(...) builds an ItemStack while Ponder indexes (load complete), before
              data components are bound in 26.1, and crashes; use .icon(texture) (textures/ponder/tag/<path>.png).
tooltip_26_1  Item.appendHoverText(stack, ctx, List<Component>, flag) -> (stack, ctx, TooltipDisplay,
              Consumer<Component>, flag): add -> accept, addAll(x) -> x.forEach(..); other list uses are flagged.
"""
import json
import os
import re


def match_brace(text, i):
    """Index just past the brace block starting at text[i] == '{' (skips strings, chars and comments)."""
    depth, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            if text.startswith('"""', i):
                j = text.find('"""', i + 3); i = (j + 3) if j >= 0 else n; continue
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == '\\' else 1
        elif c == "'":
            i += 1
            while i < n and text[i] != "'":
                i += 2 if text[i] == '\\' else 1
        elif text.startswith('//', i):
            j = text.find('\n', i); i = j if j >= 0 else n; continue
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2); i = (j + 2) if j >= 0 else n; continue
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


RECIPE_DECL = re.compile(r'\b(?:class|record)\s+(\w+)\b[^{]*?\bimplements\b[^{]*?\bRecipe<([^>{]+)>[^{]*\{', re.S)


def recipe_26_1(text):
    notes = []
    out = text
    for m in list(RECIPE_DECL.finditer(text))[::-1]:
        name = m.group(1)
        body_start = m.end() - 1
        body_end = match_brace(text, body_start)
        body = text[body_start:body_end]
        nb = body
        # assemble(Input in, HolderLookup.Provider registries) -> assemble(Input in)
        am = re.search(r'(\bassemble\s*\(\s*[\w.<>]+\s+(\w+))\s*,\s*(?:final\s+)?(?:net\.minecraft\.core\.)?HolderLookup\.Provider\s+(\w+)\s*\)', nb)
        if am:
            reg = am.group(3)
            nb = nb[:am.start()] + am.group(1) + ')' + nb[am.end():]
            blk = nb.find('{', am.start())
            inner = nb[blk:match_brace(nb, blk)]
            if re.search(r'\b' + re.escape(reg) + r'\b', inner):
                notes.append(f'{name}.assemble: body still uses `{reg}` (no HolderLookup.Provider in 26.1 assemble)')
        # concrete generic return types
        nb = re.sub(r'(public\s+)RecipeSerializer<\?(?:\s+extends\s+[^>]+>)?>(\s+getSerializer\s*\()', r'\1RecipeSerializer<' + name + r'>\2', nb)
        nb = re.sub(r'(public\s+)RecipeType<\?(?:\s+extends\s+[^>]+>)?>(\s+getType\s*\()', r'\1RecipeType<' + name + r'>\2', nb)
        # methods no longer on Recipe: keep them (callers), drop @Override
        for meth in ('canCraftInDimensions', 'getResultItem', 'getIngredients', 'getToastSymbol', 'getRemainingItems', 'isIncomplete'):
            nb = re.sub(r'@Override\s*\n(\s*)((?:public\s+)?[\w.<>?\[\], ]+\s+' + meth + r'\s*\()', r'\1\2', nb)
        if re.search(r'\bIngredient\.EMPTY\b', nb):
            nb = nb.replace('NonNullList.of(Ingredient.EMPTY, ', 'java.util.List.of(').replace('NonNullList<Ingredient> getIngredients', 'java.util.List<Ingredient> getIngredients')
            if 'Ingredient.EMPTY' in re.sub(r'//[^\n]*', '', nb):
                notes.append(f'{name}: Ingredient.EMPTY is gone (ingredients are never empty; use Optional<Ingredient>)')
        # members 26.1 requires
        adds = []
        if not re.search(r'\bplacementInfo\s*\(', nb):
            adds.append('    @Override\n    public net.minecraft.world.item.crafting.PlacementInfo placementInfo() {\n'
                        '        return net.minecraft.world.item.crafting.PlacementInfo.NOT_PLACEABLE;\n    }\n')
        if not re.search(r'\brecipeBookCategory\s*\(', nb):
            adds.append('    @Override\n    public net.minecraft.world.item.crafting.RecipeBookCategory recipeBookCategory() {\n'
                        '        return net.minecraft.world.item.crafting.RecipeBookCategories.CRAFTING_MISC;\n    }\n')
        if not re.search(r'\bshowNotification\s*\(', nb):
            adds.append('    @Override\n    public boolean showNotification() {\n        return false;\n    }\n')
        if not re.search(r'\bString\s+group\s*\(', nb):
            adds.append('    @Override\n    public String group() {\n        return "";\n    }\n')
        if adds:
            close = nb.rstrip().rfind('}')
            nb = nb[:close].rstrip() + '\n\n    // 26.1.2: recipes declare placement / book category / notification / group themselves.\n' + '\n'.join(adds) + nb[close:]
        if nb != body:
            # the map's notes for what this fixer just handled are stale now
            nb = re.sub(r'  // PORT\? [^\n]*(?:Recipe\.(?:getIngredients|canCraftInDimensions|getResultItem|assemble|getSerializer|getType)'
                        r'|RecipeSerializer\.(?:codec|streamCodec)|Ingredient\.EMPTY)[^\n]*', '', nb)
            out = out[:body_start] + nb + out[body_end:]
    return out, notes


def serializer_record(text):
    """Anonymous RecipeSerializer anywhere in the file -> new RecipeSerializer<>(codec, streamCodec) (a record in 26.1)."""
    notes = []
    nb = text
    for sm in list(re.finditer(r'new\s+RecipeSerializer<([^>]*)>\s*\(\s*\)\s*\{', nb))[::-1]:
        end = match_brace(nb, sm.end() - 1)
        anon = nb[sm.start():end]
        gap = r'\{\s*(?://[^\n]*\n\s*)*return\s+([\w.]+)\s*;'
        c = re.search(r'\bcodec\s*\(\s*\)\s*' + gap, anon)
        s_ = re.search(r'\bstreamCodec\s*\(\s*\)\s*' + gap, anon)
        if c and s_:
            nb = nb[:sm.start()] + f'new RecipeSerializer<>({c.group(1)}, {s_.group(1)})' + nb[end:]
        else:
            notes.append('RecipeSerializer is a record now: new RecipeSerializer<>(codec, streamCodec)')
    return nb, notes


def json_reload_listener(text):
    """SimpleJsonResourceReloadListener(Gson, folder) -> <JsonElement>(ExtraCodecs.JSON, FileToIdConverter.json(folder))."""
    notes = []
    if 'SimpleJsonResourceReloadListener' not in text:
        return text, notes
    t = re.sub(r'\bextends\s+SimpleJsonResourceReloadListener\b(?!\s*<)', 'extends SimpleJsonResourceReloadListener<com.google.gson.JsonElement>', text)
    t = re.sub(r'\bnew\s+SimpleJsonResourceReloadListener\b(?!\s*<)', 'new SimpleJsonResourceReloadListener<com.google.gson.JsonElement>', t)
    t2 = re.sub(r'\bsuper\(\s*(?:new\s+Gson\(\)|new\s+GsonBuilder\(\)[^,]*?\.create\(\)|[A-Z_]*GSON[A-Z_]*)\s*,\s*([^;]+?)\)\s*;',
                r'super(net.minecraft.util.ExtraCodecs.JSON, net.minecraft.resources.FileToIdConverter.json(\1));', t)
    if t2 == t and 'super(' in t and re.search(r'extends\s+SimpleJsonResourceReloadListener', t):
        notes.append('SimpleJsonResourceReloadListener: super(codec, FileToIdConverter.json(folder)) in 26.1')
    t2 = re.sub(r'  // PORT\? [^\n]*SimpleJsonResourceReloadListener\.<init>[^\n]*', '', t2)
    return t2, notes


def jei_29(text):
    """JEI 19 -> 29 (removal-deprecated API), only in files that import JEI's RecipeType (never touches Minecraft's):
    RecipeType -> types.IRecipeType, RecipeType.create(ns, path, cls) -> IRecipeType.create(Identifier, cls),
    addItemStack -> add, addRecipeCatalyst(stack, types...) -> addCraftingStation per type."""
    notes = []
    if not re.search(r'^import\s+mezz\.jei\.api\.recipe\.RecipeType;', text, re.M):
        if '.addItemStack(' in text and 'mezz.jei' in text:
            text = text.replace('.addItemStack(', '.add(')
        return text, notes
    t = re.sub(r'^import\s+mezz\.jei\.api\.recipe\.RecipeType;', 'import mezz.jei.api.recipe.types.IRecipeType;', text, flags=re.M)
    t = re.sub(r'(?<![\w.])RecipeType\.create\(\s*([^,()]+(?:\([^()]*\))?)\s*,\s*([^,()]+)\s*,',
               r'IRecipeType.create(net.minecraft.resources.Identifier.fromNamespaceAndPath(\1, \2),', t)
    t = re.sub(r'(?<![\w.])RecipeType<', 'IRecipeType<', t)
    t = t.replace('.addItemStack(', '.add(')

    def catalyst(m, t=None):
        t = m.string
        stack, types = m.group(2), [x.strip() for x in m.group(3).split(',')]
        item = re.fullmatch(r'new\s+ItemStack\((.+)\)', stack.strip())
        what = item.group(1) if item else stack
        indent = re.match(r'[ \t]*', t[t.rfind('\n', 0, m.start()) + 1:]).group(0)
        return ('\n' + indent).join(f'{m.group(1)}addCraftingStation({ty}, {what});' for ty in types)
    t = re.sub(r'(\w+\.)addRecipeCatalyst\(\s*((?:new\s+ItemStack\([^;]*?\))|[^,]+)\s*,\s*([^;]+?)\)\s*;', catalyst, t)
    return t, notes


_P = r'(?:final\s+)?(?:@\w+\s+)*'


def block_overrides_26_1(text):
    """BlockBehaviour overrides whose signature changed shape:
    updateShape(state, dir, nState, LevelAccessor level, pos, nPos) ->
        updateShape(state, LevelReader level, ScheduledTickAccess tickAccess, pos, dir, nPos, nState, RandomSource random)
        (level.scheduleTick -> tickAccess.scheduleTick; super calls reordered; writes through level are flagged)
    neighborChanged(state, level, pos, block, BlockPos fromPos, moving) ->
        neighborChanged(state, level, pos, block, @Nullable Orientation orientation, moving)
        (super calls follow; uses of fromPos are flagged)."""
    notes = []
    W = r'(?:\s|//[^\n]*)*'  # whitespace, including the trailing notes convert adds to header lines
    us = re.compile(r'(BlockState\s+updateShape\(' + W + ')' + _P + r'BlockState\s+(\w+)' + W + ',' + W + _P + r'Direction\s+(\w+)' + W + ',' + W + _P +
                    r'BlockState\s+(\w+)' + W + ',' + W + _P + r'(?:net\.minecraft\.world\.level\.)?LevelAccessor\s+(\w+)' + W + ',' + W + _P +
                    r'BlockPos\s+(\w+)' + W + ',' + W + _P + r'BlockPos\s+(\w+)' + W + r'\)' + W + r'\{')
    for m in list(us.finditer(text))[::-1]:
        st, d, ns, lv, pos, np_ = m.group(2, 3, 4, 5, 6, 7)
        head = (f'{m.group(1)}{st} state_, ' if False else m.group(1)) + (
            f'BlockState {st}, net.minecraft.world.level.LevelReader {lv}, net.minecraft.world.level.ScheduledTickAccess tickAccess, '
            f'BlockPos {pos}, Direction {d}, BlockPos {np_}, BlockState {ns}, net.minecraft.util.RandomSource random) {{')
        end = match_brace(text, m.end() - 1)
        body = text[m.end():end]
        body = re.sub(r'\b' + lv + r'\.scheduleTick\(', 'tickAccess.scheduleTick(', body)
        body = re.sub(r'super\.updateShape\(\s*(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*\)',
                      r'super.updateShape(\1, \4, tickAccess, \5, \2, \6, \3, random)', body)
        if re.search(r'\b' + lv + r'\.(setBlock|removeBlock|destroyBlock|levelEvent|playSound|addParticle|isClientSide)\b', body):
            notes.append(f'updateShape: `{lv}` is a LevelReader now (no writes/sounds/side checks here); move those to tickAccess or elsewhere')
        text = text[:m.start()] + head + body + text[end:]
    nc = re.compile(r'(void\s+neighborChanged\(' + W + _P + r'BlockState\s+\w+' + W + ',' + W + _P + r'Level\s+\w+' + W + ',' + W + _P + r'BlockPos\s+\w+' + W + ',' + W + _P +
                    r'Block\s+\w+' + W + ',' + W + ')' + _P + r'BlockPos\s+(\w+)(' + W + ',' + W + _P + r'boolean\s+\w+' + W + r'\)' + W + r'\{)')
    for m in list(nc.finditer(text))[::-1]:
        fp = m.group(2)
        end = match_brace(text, m.end() - 1)
        body = text[m.end():end]
        body = re.sub(r'(super\.neighborChanged\(\s*\w+\s*,\s*\w+\s*,\s*\w+\s*,\s*\w+\s*,\s*)' + fp + r'\b', r'\1orientation', body)
        if re.search(r'\b' + fp + r'\b', body):
            notes.append(f'neighborChanged: `{fp}` (the neighbour position) is not passed any more; derive it from the orientation or check all sides')
        text = text[:m.start()] + m.group(1) + 'net.minecraft.world.level.redstone.@org.jspecify.annotations.Nullable Orientation orientation' + m.group(3) + body + text[end:]
    text = re.sub(r'  // PORT\? [^\n]*override BlockBehaviour\.(?:updateShape|neighborChanged)\(BlockState, (?:Direction|Level)[^\n]*', '', text)
    return text, notes



_LIBMOVES = None


def libmoves_26_1(text):
    global _LIBMOVES
    if _LIBMOVES is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'libmoves.json')
        _LIBMOVES = json.load(open(p))['moves'] if os.path.exists(p) else {}
    import libmoves
    return libmoves.apply(text, _LIBMOVES), []


_ME = 'net.minecraft.client.input.MouseButtonEvent'
_KE = 'net.minecraft.client.input.KeyEvent'


def screen_input_26_1(text):
    if not re.search(r'\b(?:Screen|GuiGraphics\w*|AbstractWidget|AbstractContainerScreen)\b', text):
        return text, []
    s = text
    s = re.sub(r'public boolean mouseClicked\(double (\w+), double (\w+), int (\w+)\) \{',
               lambda m: 'public boolean mouseClicked(%s event, boolean doubleClick) {\n        double %s = event.x();\n        double %s = event.y();\n        int %s = event.button();' % (_ME, *m.groups()), s)
    s = re.sub(r'super\.mouseClicked\(\s*[^,()]+,\s*[^,()]+,\s*[^,()]+\)', 'super.mouseClicked(event, doubleClick)', s)
    s = re.sub(r'public boolean mouseReleased\(double (\w+), double (\w+), int (\w+)\) \{',
               lambda m: 'public boolean mouseReleased(%s event) {\n        double %s = event.x();\n        double %s = event.y();\n        int %s = event.button();' % (_ME, *m.groups()), s)
    s = re.sub(r'super\.mouseReleased\(\s*[^,()]+,\s*[^,()]+,\s*[^,()]+\)', 'super.mouseReleased(event)', s)
    s = re.sub(r'public boolean mouseDragged\(double (\w+), double (\w+), int (\w+), double (\w+), double (\w+)\) \{',
               lambda m: 'public boolean mouseDragged(%s event, double %s, double %s) {\n        double %s = event.x();\n        double %s = event.y();\n        int %s = event.button();' % (_ME, m.group(4), m.group(5), m.group(1), m.group(2), m.group(3)), s)
    s = re.sub(r'super\.mouseDragged\([^,()]*,[^,()]*,[^,()]*, ([^,()]*), ([^,()]*)\)', r'super.mouseDragged(event, \1, \2)', s)
    s = re.sub(r'public boolean keyPressed\(int (\w+), int (\w+), int (\w+)\) \{',
               lambda m: 'public boolean keyPressed(%s event) {\n        int %s = event.key();\n        int %s = event.scancode();\n        int %s = event.modifiers();' % (_KE, *m.groups()), s)
    s = re.sub(r'(\w+)\.keyPressed\(\w+, \w+, \w+\)', r'\1.keyPressed(event)', s)
    s = re.sub(r'protected boolean hasClickedOutside\(double (\w+), double (\w+), int (\w+), int (\w+), int \w+\) \{', r'protected boolean hasClickedOutside(double \1, double \2, int \3, int \4) {', s)
    s = re.sub(r'super\.hasClickedOutside\(([^,()]+), ([^,()]+), ([^,()]+), ([^,()]+), [^,()]+\)', r'super.hasClickedOutside(\1, \2, \3, \4)', s)
    s = re.sub(r'(?<![\w.])(?:Screen\.)?has(Shift|Control|Alt)Down\(\)', r'net.minecraft.client.Minecraft.getInstance().has\1Down()', s)
    s = s.replace('.pose().pushPose()', '.pose().pushMatrix()').replace('.pose().popPose()', '.pose().popMatrix()')
    s = re.sub(r'^[ \t]*\w+\.pose\(\)\.translate\(0(?:\.0F?)?, 0(?:\.0F?)?, [^)]+\);[^\n]*\n', '', s, flags=re.M)
    s = re.sub(r'\.pose\(\)\.translate\(([^,()]+), ([^,()]+), -?\d+(?:\.\d+)?[FfDd]?\)', r'.pose().translate(\1, \2)', s)
    s = re.sub(r'\.pose\(\)\.scale\(([^,()]+), ([^,()]+), [^,()]+\)', r'.pose().scale(\1, \2)', s)
    s = re.sub(r'\brenderSlotHighlight\((\w+), ([^,]+), ([^,]+), 0\)', r'\1.fill(\2, \3, \2 + 16, \3 + 16, 0x80FFFFFF)', s)
    s = s.replace('.renderOutline(', '.outline(').replace('.renderItemDecorations(', '.itemDecorations(').replace('.drawCenteredString(', '.centeredText(')
    s = s.replace('public void renderBackground(GuiGraphicsExtractor', 'public void extractBackground(GuiGraphicsExtractor').replace('super.renderBackground(', 'super.extractBackground(')
    notes = []
    if s != text and re.search(r'\.pose\(\)\.translate\([^,()]+, [^,()]+, [^)]+\)', s):
        notes.append('screen: a pose().translate with a z still left: GUI layering is draw order now, drop the z')
    return s, notes


def _paren_end(s, i):
    d = 0
    for j in range(i, len(s)):
        if s[j] == '(':
            d += 1
        elif s[j] == ')':
            d -= 1
            if d == 0:
                return j + 1
    return -1


def _call_chain_end(s, j):
    while True:
        m = re.match(r'\s*\.\s*\w+\s*\(', s[j:])
        if not m:
            return j
        j = _paren_end(s, j + m.end() - 1)


def registration_ids_26_1(text):
    if 'DeferredRegister' not in text and '.register(' not in text:
        return text, []
    out, pos = [], 0
    rx = re.compile(r'(\b\w+)\.register\(\s*("[^"]+")\s*,\s*\(\)\s*->\s*')
    while True:
        m = rx.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        reg = m.group(1)
        call_end = _paren_end(text, text.index('(', m.start() + len(reg)))
        body = text[m.end():call_end - 1]
        kind = 'item' if 'Item.Properties' in body else 'block' if 'BlockBehaviour.Properties' in body else None
        pm = None
        if kind:
            pat = r'new Item\.Properties\(\)' if kind == 'item' else r'BlockBehaviour\.Properties\.(?:of\(\)|ofFullCopy\()'
            pm = re.compile(pat).search(text, m.end(), call_end - 1)
        if not pm:
            out.append(text[pos:m.end()])
            pos = m.end()
            continue
        j = pm.end()
        if text[j - 1] == '(' and kind == 'block' and text[pm.start():j].endswith('ofFullCopy('):
            j = _paren_end(text, j - 1)
        b = _call_chain_end(text, j)
        props = text[pm.start():b]
        if kind == 'item':
            newbody = text[m.end():pm.start()] + 'p' + props[len('new Item.Properties()'):] + text[b:call_end - 1]
            out.append(text[pos:m.start()] + f'{reg}.registerItem({m.group(2)}, p -> {newbody})')
        else:
            newbody = text[m.end():pm.start()] + 'p' + text[b:call_end - 1]
            out.append(text[pos:m.start()] + f'{reg}.registerBlock({m.group(2)}, p -> {newbody}, () -> {props})')
        pos = call_end
    s = ''.join(out)
    s = re.sub(r'\.registerSimpleItem\(("[^"]+"), new Item\.Properties\(\)\)', r'.registerSimpleItem(\1)', s)
    s = re.sub(r'\.registerSimpleItem\(("[^"]+"), new Item\.Properties\(\)((?:\.\w+\([^()]*\))+)\)', r'.registerSimpleItem(\1, p -> p\2)', s)
    s = re.sub(r'\.registerSimpleBlock\(("[^"]+"),\s*BlockBehaviour\.Properties\.of\(\)', r'.registerSimpleBlock(\1, () -> BlockBehaviour.Properties.of()', s)
    return s, []


def jade_split_26_1(text):
    notes = []
    decl = re.compile(r'implements\s+I(Block|Entity)ComponentProvider\s*,\s*(IServerDataProvider<\w+>)')
    m = decl.search(text)
    if m and 'appendTooltip(' in text:
        kind, data = m.group(1), m.group(2)
        text = text[:m.start()] + 'implements ' + data + text[m.end():]
        a = text.find('    @Override\n    public void appendTooltip(')
        if a >= 0:
            b = match_brace(text, text.index('{', a))
            meth = text[a:b]
            text = text[:a] + text[b:].lstrip('\n')
            meth = '\n'.join(('    ' + l if l else l) for l in meth.split('\n'))
            k = text.rindex('}')
            text = (text[:k].rstrip() + '\n\n    /** The tooltip half (Jade 1.21.6+: data and component providers are separate objects, same uid). */\n'
                    f'    public enum Client implements I{kind}ComponentProvider {{\n        INSTANCE;\n\n{meth}\n\n'
                    '        @Override\n        public net.minecraft.resources.Identifier getUid() {\n            return ' + 'OUTER.INSTANCE.getUid();\n        }\n    }\n}\n')
            outer = re.search(r'\b(?:enum|class)\s+(\w+)', text).group(1)
            text = text.replace('OUTER.INSTANCE', outer + '.INSTANCE')
        else:
            notes.append('jade: provider implements both component and data provider; move appendTooltip to a separate client provider')
    # plugin side: a provider registered both as data provider and as component is one that gets split
    both = set(re.findall(r'register(?:Block|Entity)DataProvider\((\w+)\.INSTANCE', text)) & \
        set(re.findall(r'register(?:Block|Entity)Component\((\w+)\.INSTANCE', text))
    for name in both:
        text = re.sub(r'(register(?:Block|Entity)Component\()' + name + r'\.INSTANCE', r'\1' + name + '.Client.INSTANCE', text)
    return text, notes


_W = r'(?:\s|//[^\n]*)*'
_GET_DEFAULTS = {'Int': '0', 'Long': '0L', 'Float': '0.0F', 'Double': '0.0', 'Boolean': 'false', 'String': '""', 'Byte': '(byte) 0',
                 'Short': '(short) 0'}


def _rewrite_method(text, head_rx, new_head, body_fn):
    """For each method header matching head_rx (ends at '{'): replace the header, run body_fn(match, body) -> (body, notes)."""
    notes = []
    for m in list(re.finditer(head_rx, text))[::-1]:
        end = match_brace(text, m.end() - 1)
        body, n = body_fn(m, text[m.end():end])
        notes += n
        text = text[:m.start()] + new_head(m) + body + text[end:]
    return text, notes


def be_save_26_1(text):
    if 'CompoundTag' not in text:
        return text, []
    VO, VI = 'net.minecraft.world.level.storage.ValueOutput', 'net.minecraft.world.level.storage.ValueInput'
    T = r'(?:net\.minecraft\.nbt\.)?CompoundTag'
    P = r'(?:net\.minecraft\.core\.)?HolderLookup\.Provider'
    notes = []

    def save_body(m, body):
        tag, reg = m.group(2), m.group(3)
        body = re.sub(r'super\.saveAdditional\(\s*' + tag + r'\s*,\s*' + reg + r'\s*\)', 'super.saveAdditional(' + tag + ')', body)
        body = re.sub(r'\b' + tag + r'\.put\((\s*"[^"]*"\s*), ([\w.()]+?)\.save(Optional)?\(\s*' + reg + r'\s*\)\)',
                      lambda g: f'{tag}.store({g.group(1).strip()}, net.minecraft.world.item.ItemStack.{"OPTIONAL_CODEC" if g.group(3) else "CODEC"}, {g.group(2)})', body)
        body = re.sub(r'ContainerHelper\.saveAllItems\(\s*' + tag + r'\s*,\s*([^,()]+?)\s*,\s*' + reg + r'\s*\)', 'ContainerHelper.saveAllItems(' + tag + r', \1)', body)
        body = re.sub(r'\b' + tag + r'\.putString\((\s*"[^"]*"\s*), Component\.Serializer\.toJson\(([^,()]+), ' + reg + r'\)\)',
                      lambda g: f'{tag}.storeNullable({g.group(1).strip()}, net.minecraft.network.chat.ComponentSerialization.CODEC, {g.group(2)})', body)
        n = []
        if re.search(r'\b' + tag + r'\.(put|getCompound|getList)\(', body):
            n.append(f'saveAdditional: `{tag}.put(...)` / compounds / lists: use {tag}.store(key, CODEC, value), {tag}.child(key), {tag}.list(key, CODEC)')
        if re.search(r'\b' + reg + r'\b', body):
            n.append(f'saveAdditional: `{reg}` (registries) is gone; codecs get them from the ValueOutput')
        return body, n

    def load_body(m, body):
        tag, reg = m.group(2), m.group(3)
        body = re.sub(r'super\.loadAdditional\(\s*' + tag + r'\s*,\s*' + reg + r'\s*\)', 'super.loadAdditional(' + tag + ')', body)
        body = re.sub(r'ItemStack\.parseOptional\(\s*' + reg + r'\s*,\s*' + tag + r'\.getCompound(?:OrEmpty)?\((\s*"[^"]*"\s*)\)\)',
                      lambda g: f'{tag}.read({g.group(1).strip()}, ItemStack.OPTIONAL_CODEC).orElse(ItemStack.EMPTY)', body)
        body = re.sub(r'ContainerHelper\.loadAllItems\(\s*' + tag + r'\s*,\s*([^,()]+?)\s*,\s*' + reg + r'\s*\)', 'ContainerHelper.loadAllItems(' + tag + r', \1)', body)
        body = re.sub(r'\b' + tag + r'\.getCompound(?:OrEmpty)?\(', tag + '.childOrEmpty(', body)
        body = re.sub(r'\b' + tag + r'\.get(Int|Long|Float|Double|Boolean|String|Byte|Short)\((\s*"[^"]*"\s*)\)',
                      lambda g: f'{tag}.get{g.group(1)}Or({g.group(2).strip()}, {_GET_DEFAULTS[g.group(1)]})', body)
        n = []
        if re.search(r'\b' + tag + r'\.(contains|getCompound|getList|get)\(', body):
            n.append(f'loadAdditional: `{tag}.contains/getCompound/getList/get`: use {tag}.read(key, CODEC), {tag}.child(key), {tag}.list(key, CODEC) (Optional results)')
        if re.search(r'\b' + reg + r'\b', body):
            n.append(f'loadAdditional: `{reg}` (registries) is gone; codecs get them from the ValueInput')
        return body, n

    def strip_body(m, body):
        tag = m.group(2)
        return re.sub(r'\b' + tag + r'\.remove\(', tag + '.discard(', body), []

    text, n1 = _rewrite_method(text, r'(void\s+saveAdditional\(' + _W + ')' + _P + T + r'\s+(\w+)' + _W + ',' + _W + _P + P + r'\s+(\w+)' + _W + r'\)' + _W + r'\{',
                               lambda m: m.group(1) + VO + ' ' + m.group(2) + ') {', save_body)
    text, n2 = _rewrite_method(text, r'(void\s+loadAdditional\(' + _W + ')' + _P + T + r'\s+(\w+)' + _W + ',' + _W + _P + P + r'\s+(\w+)' + _W + r'\)' + _W + r'\{',
                               lambda m: m.group(1) + VI + ' ' + m.group(2) + ') {', load_body)
    text, n3 = _rewrite_method(text, r'(void\s+removeComponentsFromTag\(' + _W + ')' + _P + T + r'\s+(\w+)' + _W + r'\)' + _W + r'\{',
                               lambda m: m.group(1) + VO + ' ' + m.group(2) + ') {', strip_body)
    return text, n1 + n2 + n3


def tooltip_26_1(text):
    if 'appendHoverText' not in text:
        return text, []
    rx = (r'(void\s+appendHoverText\(' + _W + ')(' + _P + r'ItemStack\s+\w+' + _W + ',' + _W + _P + r'(?:Item\.)?TooltipContext\s+\w+)' + _W + ',' + _W +
          _P + r'(?:java\.util\.)?List<\s*(?:net\.minecraft\.network\.chat\.)?Component\s*>\s+(\w+)' + _W + ',' + _W + '(' + _P + r'TooltipFlag\s+\w+)' + _W + r'\)' + _W + r'\{')

    def body_fn(m, body):
        lst = m.group(3)
        body = re.sub(r'\b' + lst + r'\.add\(', lst + '.accept(', body)
        body = re.sub(r'\b' + lst + r'\.addAll\(([^;]+)\);', lambda g: f'{g.group(1)}.forEach({lst});', body)
        body = re.sub(r'(super\.appendHoverText\(\s*\w+\s*,\s*\w+\s*,\s*)' + lst + r'(\s*,)', r'\1display, ' + lst + r'\2', body)
        n = []
        if re.search(r'\b' + lst + r'\b(?!\.accept\(|\)|\s*,\s*\w+\)\s*;)', body):
            n.append(f'appendHoverText: `{lst}` is a Consumer<Component> now; helpers that took the List need a Consumer')
        return body, n

    return _rewrite_method(text, rx, lambda m: m.group(1) + m.group(2) + ', net.minecraft.world.item.component.TooltipDisplay display, '
                           'java.util.function.Consumer<net.minecraft.network.chat.Component> ' + m.group(3) + ', ' + m.group(4) + ') {', body_fn)


def ponder_26_1(text):
    if 'PonderTagRegistrationHelper' in text and re.search(r'\.registerTag\([^;]*?\.item\(', text, re.S):
        return text, ['ponder: tag icon via .item(...) crashes at load complete in 26.1 (components not bound yet); use .icon(<texture id>) with textures/ponder/tag/<path>.png']
    return text, []

FIXERS = [libmoves_26_1, recipe_26_1, serializer_record, json_reload_listener, jei_29, block_overrides_26_1,
          screen_input_26_1, registration_ids_26_1, jade_split_26_1, be_save_26_1, tooltip_26_1, ponder_26_1]


def apply_all(text):
    notes = []
    for f in FIXERS:
        text, n = f(text)
        notes += n
    return text, notes
