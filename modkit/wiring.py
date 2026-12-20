"""`modkit wiring` (also part of `check`): project wiring the compiler can't see.

- RECIPE_SYNC (ERR): a recipe type registered in AllRecipeTypes but not sent to the client in Create.onDatapackSync
  (JEI and client-side lookups then see none).
- RECIPE_JEI (ERR): ... not referenced in compat/jei (owner rule: every recipe type gets a JEI category).
  Both only for types Create's own JEI plugin shows (Create has no category for BASIN, for example); types listed in
  modkit.json `wiring_ignore` are skipped.
- TICKER_OVERRIDE (WRN): an IBE block overrides getTicker just to tick (both sides or a client half). IBE ticks
  SmartBlockEntities on both sides, as Create does; drop the override and guard server work with isClientSide().
- IBE_TICK_SIDE (ERR): IBE.getTicker itself got a side check again (client animation would stop, e.g. the arm).
"""
import os
import re

import portfix


def _java(c):
    for root in c.java:
        for dp, _, fs in os.walk(root):
            for f in fs:
                if f.endswith('.java'): yield os.path.join(dp, f)


def recipe_wiring(c, ignore=()):
    out = []
    base = None
    for p in _java(c):
        if p.endswith(os.sep + 'AllRecipeTypes.java'): base = os.path.dirname(p)
    if not base: return out
    rt = portfix.code_only(open(os.path.join(base, 'AllRecipeTypes.java'), encoding='utf8').read())
    types = re.findall(r'public static final Entry\s+(\w+)\s*=', rt)
    create = open(os.path.join(base, 'Create.java'), encoding='utf8').read() if os.path.exists(os.path.join(base, 'Create.java')) else ''
    sync = re.search(r'sendRecipes\((.*?)\);', create, re.S)
    sync = sync.group(1) if sync else ''
    jei = ''
    jd = os.path.join(base, 'compat', 'jei')
    for dp, _, fs in os.walk(jd):
        for f in fs:
            if f.endswith('.java'): jei += open(os.path.join(dp, f), encoding='utf8').read()
    ref_jei = ''
    for r in c.ref_java:
        for dp, _, fs in os.walk(os.path.join(r, 'com', 'simibubi', 'create', 'compat', 'jei')):
            for f in fs:
                if f.endswith('.java'): ref_jei += open(os.path.join(dp, f), encoding='utf8').read()
    for t in types:
        if t in ignore: continue
        in_ref = not ref_jei or re.search(r'AllRecipeTypes\.' + t + r'\b', ref_jei)
        in_jei = re.search(r'AllRecipeTypes\.' + t + r'\b', jei)
        if not (in_ref or in_jei): continue   # Create shows it nowhere either (e.g. BASIN)
        if not re.search(r'AllRecipeTypes\.' + t + r'\b', sync):
            out.append(f'ERR RECIPE_SYNC AllRecipeTypes.{t}: not in Create.onDatapackSync sendRecipes')
        if jei and not in_jei:
            out.append(f'ERR RECIPE_JEI AllRecipeTypes.{t}: no JEI category (compat/jei)')
    return out


def ticker_overrides(c):
    """IBE ticks SmartBlockEntities on both sides (Create's SmartBlockEntityTicker). A getTicker override that only
    re-adds a tick (both sides, or a client half) is redundant and splits Create's tick; one that ticks only one side
    is a regression. Overrides that return null for some states and otherwise IBE.super are fine."""
    out = []
    for p in _java(c):
        t = portfix.code_only(open(p, encoding='utf8', errors='replace').read())
        if p.endswith(os.sep + 'IBE.java') and re.search(r'interface\s+IBE\b', t):
            m = re.search(r'getTicker\s*\([^)]*\)\s*\{(.*?)\n\t\}', t, re.S)
            if m and 'isClientSide' in m.group(1):
                out.append(f'ERR IBE_TICK_SIDE {c.rel(p)}: IBE.getTicker must tick SmartBlockEntities on both sides')
            continue
        if not re.search(r'\bIBE<', t): continue
        m = re.search(r'getTicker\s*\([^)]*\)\s*\{(.*?)\n\t\}', t, re.S)
        if not m: continue
        b = m.group(1)
        if re.search(r'\.(?:tick|clientTick)\s*\(\)|isClientSide', b):
            out.append(f'WRN TICKER_OVERRIDE {c.rel(p)}: getTicker re-adds or splits the tick; IBE already ticks both '
                       f'sides. Drop it and guard server-only work in tick() with level.isClientSide()')
    return out


def run(c):
    ignore = set((c.d.get('wiring_ignore') or []))
    return recipe_wiring(c, ignore) + ticker_overrides(c)
