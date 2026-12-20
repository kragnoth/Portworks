#!/usr/bin/env python3
"""Static content check (no compiler, no Minecraft sources needed).

Usage: python3 tools/dev/check_content.py [-v]

Catches the "registered but never wired" gaps that only show up in game:
  1. Every item registered in AllItems has: assets/create/items/<id>.json, the model that file points to,
     every texture that model uses, and an `item.create.<id>` lang key.
  2. Every block registered in AllBlocks has a `block.create.<id>` lang key.
  3. Every recipe JSON under data/create/recipe:
       - `type` is minecraft:*, or a create:* type listed in AllRecipeTypes
       - every `create:<id>` it mentions (ingredients, results, keys) is registered somewhere in the Java code
       - every `#create:` / `#c:` tag it uses has a tag file in this repo (`#c:` tags NeoForge ships are only
         reported as notes, not errors)
  4. Every JSON file under src/main/resources parses.
  5. Every block has a loot table (helper blocks: see NO_LOOT) and is in a minecraft:mineable/* tag
     (missing from every mineable tag is reported as a note, since a few blocks are meant to be unbreakable-by-tool).
Prints one line per problem and a summary. Exit code 1 if there are errors.
"""
import json, os, re, sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JAVA = os.path.join(REPO, 'src', 'main', 'java')
RES = os.path.join(REPO, 'src', 'main', 'resources')
ASSETS = os.path.join(RES, 'assets', 'create')
DATA = os.path.join(RES, 'data')
NS = 'create'

errors, notes = [], []
ext_tags = set()


def err(msg):
    errors.append(msg)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def java_files():
    for root, _, files in os.walk(JAVA):
        for f in files:
            if f.endswith('.java'):
                yield os.path.join(root, f)


# ---- registrations -------------------------------------------------------------------------------------------
all_java = {p: read(p) for p in java_files()}
block_ids = {}   # Java constant -> id
for text in all_java.values():
    for const, rid in re.findall(r'(\w+)\s*=\s*BLOCKS\.register\w*\(\s*"([a-z0-9_/]+)"', text):
        block_ids[const] = rid

items_src = all_java.get(os.path.join(JAVA, 'com', 'simibubi', 'create', 'AllItems.java'), '')
item_ids = set()
for const, rid in re.findall(r'(\w+)\s*=\s*ITEMS\.register(?:Simple)?Item\(\s*"([a-z0-9_/]+)"', items_src):
    item_ids.add(rid)
for rid in re.findall(r'ITEMS\.register\(\s*"([a-z0-9_/]+)"', items_src):
    item_ids.add(rid)
for ref in re.findall(r'ITEMS\.registerSimpleBlockItem\(\s*AllBlocks\.(\w+)', items_src):
    if ref in block_ids:
        item_ids.add(block_ids[ref])
    else:
        notes.append(f'AllItems: block item for AllBlocks.{ref} not resolved (checked by hand?)')

# registrations made through helper methods (palettes: cube(root, "cut_x"), encasedShaft("brass", ...)):
# reuse modkit's registry scan when it is available
try:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'modkit'))
    import modkit as _mk
    _reg, _ = _mk.scan_registry(_mk.Cfg(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'modkit.json')))
    for _n in _reg['block']:
        block_ids.setdefault('@' + _n, _n)
    item_ids.update(_reg['item'])
except Exception as _e:  # modkit not installed: helper registrations show as unknown ids
    notes.append(f'modkit registry scan unavailable ({_e.__class__.__name__}); helper-method registrations not seen')

# every string literal given as the first argument of some register*/Entry call counts as a known id
known = set(item_ids) | set(block_ids.values())
for text in all_java.values():
    known.update(re.findall(r'\.register\w*\(\s*"([a-z0-9_/]+)"', text))
    known.update(re.findall(r'new Entry\(\s*"([a-z0-9_/]+)"', text))

recipe_types = set(re.findall(r'new Entry\(\s*"([a-z0-9_/]+)"',
                              all_java.get(os.path.join(JAVA, 'com', 'simibubi', 'create', 'AllRecipeTypes.java'), '')))

# ---- 4. JSON parses --------------------------------------------------------------------------------------------
for root, _, files in os.walk(RES):
    for f in files:
        if f.endswith('.json') or f.endswith('.mcmeta'):
            p = os.path.join(root, f)
            try:
                json.loads(read(p))
            except Exception as e:  # noqa
                err(f'bad JSON {os.path.relpath(p, REPO)}: {e}')

lang = {}
lang_path = os.path.join(ASSETS, 'lang', 'en_us.json')
if os.path.exists(lang_path):
    lang = json.loads(read(lang_path))
else:
    err('missing assets/create/lang/en_us.json')


def texture_exists(ref):
    ns, _, path = ref.partition(':') if ':' in ref else ('minecraft', '', ref)
    if ns != NS:
        return True  # vanilla / other mod: cannot check here
    return os.path.exists(os.path.join(ASSETS, 'textures', path + '.png'))


def model_exists(ref):
    ns, _, path = ref.partition(':') if ':' in ref else ('minecraft', '', ref)
    if ns != NS:
        return True
    return os.path.exists(os.path.join(ASSETS, 'models', path + '.json'))


def model_textures(ref, seen=None):
    """Yield (model, texture) for a create: model and its create: parents."""
    seen = seen or set()
    ns, _, path = ref.partition(':') if ':' in ref else ('minecraft', '', ref)
    if ns != NS or ref in seen:
        return
    seen.add(ref)
    p = os.path.join(ASSETS, 'models', path + '.json')
    if not os.path.exists(p):
        return
    data = json.loads(read(p))
    for v in data.get('textures', {}).values():
        if isinstance(v, str) and not v.startswith('#'):
            yield ref, v
    if 'parent' in data:
        yield from model_textures(data['parent'], seen)


def collect_models(node):
    """All model ids referenced anywhere in an item definition."""
    out = []
    if isinstance(node, dict):
        if isinstance(node.get('model'), str):
            out.append(node['model'])
        for v in node.values():
            out.extend(collect_models(v))
    elif isinstance(node, list):
        for v in node:
            out.extend(collect_models(v))
    return out


# ---- 1. items ----------------------------------------------------------------------------------------------------
for rid in sorted(item_ids):
    d = os.path.join(ASSETS, 'items', rid + '.json')
    if not os.path.exists(d):
        err(f'item {rid}: missing assets/create/items/{rid}.json')
    else:
        for m in collect_models(json.loads(read(d))):
            if not model_exists(m):
                err(f'item {rid}: item definition points at missing model {m}')
            else:
                for model, tex in model_textures(m):
                    if not texture_exists(tex):
                        err(f'item {rid}: model {model} uses missing texture {tex}')
    if f'item.{NS}.{rid}' not in lang and f'block.{NS}.{rid}' not in lang:
        err(f'item {rid}: no lang key item.{NS}.{rid}')

# ---- 2. blocks ---------------------------------------------------------------------------------------------------
for rid in sorted(set(block_ids.values())):
    if f'block.{NS}.{rid}' not in lang:
        err(f'block {rid}: no lang key block.{NS}.{rid}')

# ---- 5. loot tables and mineable tags ---------------------------------------------------------------------------
NO_LOOT = {'crushing_wheel_controller', 'water_wheel_structure', 'hydro_dam_structure', 'hydro_dam_housing_structure'}
loot_dir = os.path.join(DATA, NS, 'loot_table', 'blocks')
mineable = set()
mdir = os.path.join(DATA, 'minecraft', 'tags', 'block', 'mineable')
if os.path.isdir(mdir):
    for f in os.listdir(mdir):
        if f.endswith('.json'):
            for v in json.loads(read(os.path.join(mdir, f))).get('values', []):
                if isinstance(v, str) and v.startswith(NS + ':'):
                    mineable.add(v.split(':', 1)[1])
for rid in sorted(set(block_ids.values())):
    if rid not in NO_LOOT and not os.path.exists(os.path.join(loot_dir, rid + '.json')):
        err(f'block {rid}: no loot table data/create/loot_table/blocks/{rid}.json')
    if rid not in mineable and rid not in NO_LOOT:
        notes.append(f'block {rid}: in no minecraft:mineable/* tag')

# ---- 3. recipes --------------------------------------------------------------------------------------------------
recipe_dir = os.path.join(DATA, NS, 'recipe')
id_re = re.compile(r'^(#?)(create|c):([a-z0-9_/.]+)$')


def tag_file(ns, name):
    return os.path.join(DATA, ns, 'tags', 'item', name + '.json')


def walk(node, path, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == 'type' and isinstance(v, str):
                out['types'].append(v)
            else:
                walk(v, path + [k], out)
    elif isinstance(node, list):
        for v in node:
            walk(v, path, out)
    elif isinstance(node, str):
        m = id_re.match(node)
        if m:
            out['ids'].append((m.group(1) == '#', m.group(2), m.group(3)))


for root, _, files in os.walk(recipe_dir):
    for f in sorted(files):
        if not f.endswith('.json'):
            continue
        p = os.path.join(root, f)
        rel = os.path.relpath(p, REPO)
        try:
            data = json.loads(read(p))
        except Exception:  # already reported
            continue
        out = {'types': [], 'ids': []}
        walk(data, [], out)
        for t in out['types']:
            if t.startswith(NS + ':') and t.split(':', 1)[1] not in recipe_types:
                err(f'{rel}: unknown recipe type {t}')
        for is_tag, ns, name in out['ids']:
            if is_tag:
                if not os.path.exists(tag_file(ns, name)):
                    if ns == NS:
                        err(f'{rel}: tag #{ns}:{name} has no tag file')
                    else:
                        ext_tags.add(f'#{ns}:{name}')
            elif ns == NS and name not in known:
                err(f'{rel}: unknown id {ns}:{name}')

print(f'items: {len(item_ids)}  blocks: {len(set(block_ids.values()))}  recipe types: {len(recipe_types)}')
for n in sorted(set(notes)):
    print('note:', n)
if ext_tags:
    print(f'note: {len(ext_tags)} c: tags used but not defined in this repo (fine if NeoForge ships them): '
          + ', '.join(sorted(ext_tags)) if '-v' in sys.argv else
          f'note: {len(ext_tags)} c: tags used but not defined in this repo (NeoForge ships them; -v lists them)')
for e in errors:
    print('ERROR:', e)
print(f'errors: {len(errors)}')
sys.exit(1 if errors else 0)
