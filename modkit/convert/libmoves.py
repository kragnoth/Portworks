"""Class moves in libraries a mod depends on (Catnip, Ponder, Flywheel ...) between their 1.21.1 and 26.1.2 builds.

    python3 tools/modkit/convert/libmoves.py build OUT.json --old A.jar B.jar --new C.jar D.jar [--prefix net.createmod.]

A class is "moved" when its old name is gone from the new jars and exactly one new class has the same simple name
(same nesting) in the same library family (`net.createmod`, `dev.engine_room`); mixins are skipped. Ambiguous names are listed under "ambiguous" and left alone. `apply(text, moves)` rewrites imports and
fully qualified uses; structural.py runs it on every converted file with convert/libmoves.json.
"""
import json
import os
import re
import sys
import zipfile


def classes(jars, prefixes):
    out = set()
    for j in jars:
        with zipfile.ZipFile(j) as z:
            for n in z.namelist():
                if not n.endswith('.class') or n.startswith('META-INF') or 'package-info' in n or 'module-info' in n:
                    continue
                fq = n[:-6].replace('/', '.')
                if re.search(r'\$\d', fq) or (prefixes and not fq.startswith(tuple(prefixes))):
                    continue
                out.add(fq.replace('$', '.'))
    return out


def simple(fq):
    """Simple name with nesting: Outer.Inner for nested classes (package parts are lower case)."""
    parts = fq.split('.')
    i = next((k for k, p in enumerate(parts) if p[:1].isupper()), len(parts) - 1)
    return '.'.join(parts[i:])


def build(old_jars, new_jars, prefixes):
    old, new = classes(old_jars, prefixes), classes(new_jars, prefixes)
    by_simple = {}
    for fq in new:
        by_simple.setdefault(simple(fq), []).append(fq)
    moves, ambiguous = {}, {}
    for fq in sorted(old - new):
        if '.' in simple(fq):
            continue  # nested classes follow their outer class
        if '.mixin.' in fq:
            continue  # mixins are internal
        root = '.'.join(fq.split('.')[:2])  # stay inside the same library family (net.createmod, dev.engine_room)
        cands = [c for c in by_simple.get(simple(fq), []) if c.startswith(root + '.') and '.mixin.' not in c]
        if len(cands) == 1:
            moves[fq] = cands[0]
        elif cands:
            ambiguous[fq] = sorted(cands)
    return {'moves': moves, 'ambiguous': ambiguous}


def apply(text, moves):
    """Rewrites `import old.Fqn;` / `import static old.Fqn.x;` and fully qualified `old.Fqn` uses."""
    if not moves or not any(p in text for p in ('net.createmod', 'dev.engine_room')):
        return text
    hits = [(o, n) for o, n in moves.items() if o in text]
    if not hits:
        return text
    out = []
    for line in text.split('\n'):
        st = line.lstrip()
        if not st.startswith(('*', '/*', '//')):  # code only: comments keep naming what they name
            for old, new in hits:
                if old in line:
                    line = re.sub(r'(?<![\w.])' + re.escape(old) + r'(?![\w])', new, line)
        out.append(line)
    return '\n'.join(out)


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['build'])
    ap.add_argument('out')
    ap.add_argument('--old', nargs='+', required=True)
    ap.add_argument('--new', nargs='+', required=True)
    ap.add_argument('--prefix', nargs='*', default=['net.createmod.', 'dev.engine_room.'])
    a = ap.parse_args()
    data = build(a.old, a.new, a.prefix)
    data['built_from'] = {'old': [os.path.basename(j) for j in a.old], 'new': [os.path.basename(j) for j in a.new]}
    json.dump(data, open(a.out, 'w'), indent=1, sort_keys=True)
    print(f"{len(data['moves'])} moves, {len(data['ambiguous'])} ambiguous -> {a.out}")


def build_textures(old_jar, new_jar):
    """Vanilla textures that moved folder between two Minecraft jars (same file name, same top folder, one match)."""
    import collections

    def tex(j):
        p = 'assets/minecraft/textures/'
        with zipfile.ZipFile(j) as z:
            return {n[len(p):-4] for n in z.namelist() if n.startswith(p) and n.endswith('.png')}
    old, new = tex(old_jar), tex(new_jar)
    by = collections.defaultdict(list)
    for t in new:
        by[os.path.basename(t)].append(t)
    moves = {}
    for t in sorted(old - new):
        c = [x for x in by.get(os.path.basename(t), []) if x.split('/')[0] == t.split('/')[0]]
        if len(c) == 1:
            moves['minecraft:' + t] = 'minecraft:' + c[0]
    return moves
