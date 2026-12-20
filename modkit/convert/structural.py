"""Structural fixers: rewrites the API map can't express member by member, applied by convert.py after the map edits.

Each fixer takes the file text and returns (text, notes). Notes become `// PORT?` lines in the report. Fixers only
touch code they recognise exactly; anything else is left for the LLM pass.

recipe_26_1   classes implementing Recipe<...> (1.21.1 -> 26.1.2):
              assemble(in, HolderLookup.Provider) -> assemble(in); getSerializer()/getType() return the concrete
              generic types; canCraftInDimensions / getResultItem / getIngredients lose @Override (no longer on
              Recipe; kept for callers); placementInfo / recipeBookCategory / showNotification / group added when
              missing; anonymous RecipeSerializer -> new RecipeSerializer<>(codec, streamCodec) (it's a record now).
"""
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


FIXERS = [recipe_26_1, serializer_record, json_reload_listener, jei_29, block_overrides_26_1]


def apply_all(text):
    notes = []
    for f in FIXERS:
        text, n = f(text)
        notes += n
    return text, notes
