#!/usr/bin/env python3
"""texcheck: finds sprite-shift / texture references in Java that point at texture files which don't exist
(they show up in game as the magenta-black missing texture).

Standalone, no config: python3 tools/texcheck.py [--src DIR] [--assets DIR] [--ns create]
Defaults: src/main/java, src/main/resources/assets/<ns>. Works for any mod that names textures through
CTSpriteShifter.getCT(type, id, id) or SpriteShifter.get(id, id) (Create and its addons).

How: it reads each Java file that calls those two terminals, follows the file's own helper methods
(getCT(type, name), omni(name), vault(name) ...) by binding their String parameters from the literal call sites,
evaluates string concatenation, local `String x = ...;` and ternaries, and checks textures/<path>.png exists.
Anything that can't be resolved statically (loop variables, config values) is skipped and counted, never guessed.
Exit code 1 if a texture is missing.
"""
import argparse, itertools, os, re, sys

TERMINALS = {'CTSpriteShifter.getCT': 3, 'SpriteShifter.get': 2}
KW = {'if', 'for', 'while', 'switch', 'return', 'new', 'catch', 'super', 'this'}


def balanced(s, i):
    """s[i] == '(' -> index after matching ')', skipping strings."""
    d, j, q = 0, i, False
    while j < len(s):
        c = s[j]
        if q:
            if c == '\\': j += 1
            elif c == '"': q = False
        elif c == '"': q = True
        elif c == '(': d += 1
        elif c == ')':
            d -= 1
            if d == 0: return j + 1
        j += 1
    return len(s)


def split_top(s, sep):
    out, d, q, cur, i = [], 0, False, '', 0
    while i < len(s):
        c = s[i]
        if q:
            cur += c
            if c == '\\': i += 1; cur += s[i] if i < len(s) else ''
            elif c == '"': q = False
        elif c == '"': q = True; cur += c
        elif c in '([{': d += 1; cur += c
        elif c in ')]}': d -= 1; cur += c
        elif c == sep and d == 0: out.append(cur); cur = ''
        else: cur += c
        i += 1
    out.append(cur)
    return [x.strip() for x in out]


def ev(e, env):
    """string expression -> list of possible values, or None if not resolvable."""
    e = e.strip()
    while e.startswith('(') and balanced(e, 0) == len(e): e = e[1:-1].strip()
    q = split_top(e, '?')
    if len(q) == 2 and ':' in q[1]:
        a, b = split_top(q[1], ':')[:2]
        ra, rb = ev(a, env), ev(b, env)
        return None if ra is None or rb is None else ra + rb
    parts = split_top(e, '+')
    if len(parts) > 1:
        vals = [ev(p, env) for p in parts]
        if any(v is None for v in vals): return None
        return [''.join(c) for c in itertools.islice(itertools.product(*vals), 64)]
    m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', e)
    if m: return [m.group(1)]
    if re.fullmatch(r'\w+', e): return env.get(e)
    m = re.fullmatch(r'(?:\w+\.)?(?:asResource|withDefaultNamespace|parse)\((.*)\)', e, re.S)
    if m: return ev(m.group(1), env)
    m = re.fullmatch(r'(?:Identifier|ResourceLocation)\.fromNamespaceAndPath\((.*)\)', e, re.S)
    if m:
        a = split_top(m.group(1), ',')
        return ev(a[-1], env)
    return None


def methods(src):
    """name/arity -> list of (params, body, offset). Only methods with a body at class level."""
    out = {}
    for m in re.finditer(r'(?:private|public|protected|static|\s)+[\w<>\[\], .?]+?\s+(\w+)\(([^()]*)\)\s*(?:throws [\w, .]+)?\{', src):
        name = m.group(1)
        if name in KW: continue
        b = m.end() - 1
        d, j = 0, b
        while j < len(src):
            if src[j] == '{': d += 1
            elif src[j] == '}':
                d -= 1
                if d == 0: break
            j += 1
        params = [p.split()[-1] for p in split_top(m.group(2), ',') if p.strip()]
        ptypes = [p.split()[-2] if len(p.split()) > 1 else '' for p in split_top(m.group(2), ',') if p.strip()]
        out.setdefault((name, len(params)), []).append((params, ptypes, src[b + 1:j], b))
    return out


def calls(text, base=0):
    """yield (name, [arg exprs], absolute offset) for every call in text."""
    for m in re.finditer(r'\b((?:[A-Z]\w*\.)?[a-z]\w*)\(', text):
        name = m.group(1)
        if name in KW: continue
        end = balanced(text, m.end() - 1)
        yield name, split_top(text[m.end():end - 1], ','), base + m.start()


def check(path, assets, ns, report, stats):
    src = open(path, encoding='utf8', errors='replace').read()
    if not re.search(r'CTSpriteShifter\.getCT|SpriteShifter\.get', src): return
    ms = methods(src)
    line = lambda off: src.count('\n', 0, off) + 1

    def local_env(body, env):
        env = dict(env)
        for m in re.finditer(r'String\s+(\w+)\s*=\s*([^;]+);', body):
            v = ev(m.group(2), env)
            if v is not None: env[m.group(1)] = v
        return env

    def terminal(name, args, env, off):
        if len(args) != TERMINALS[name]: return
        for a in (args[1:] if name == 'CTSpriteShifter.getCT' else args):
            vals = ev(a, env)
            if vals is None: stats['skipped'] += 1; continue
            for v in vals:
                v = v.split(':')[-1]
                f = os.path.join(assets, 'textures', v + '.png')
                stats['checked'] += 1
                if not os.path.exists(f): report.add((path, line(off), v))

    def walk(text, env, base, depth):
        for name, args, off in calls(text, base):
            if name in TERMINALS: terminal(name, args, env, off); continue
            key = (name.split('.')[-1], len(args))
            if depth > 6 or key not in ms: continue
            vals = [ev(a, env) for a in args]
            for params, ptypes, body, b in ms[key]:
                bind = {p: v for p, t, v in zip(params, ptypes, vals) if v is not None and t == 'String'}
                if any(t == 'String' and v is None for t, v in zip(ptypes, vals)): continue
                for combo in itertools.islice(itertools.product(*[bind[p] for p in bind]) if bind else [()], 16):
                    e2 = local_env(body, dict(zip(bind, [[c] for c in combo])))
                    walk(body, e2, b + 1, depth + 1)

    # roots: everything in the file, parameters unbound (calls needing them are skipped, reached via call sites)
    walk(src, {}, 0, 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--src', default='src/main/java')
    ap.add_argument('--ns', default='create')
    ap.add_argument('--assets')
    a = ap.parse_args()
    assets = a.assets or os.path.join('src/main/resources/assets', a.ns)
    report, stats = set(), {'checked': 0, 'skipped': 0}
    for dp, _, fs in os.walk(a.src):
        for f in fs:
            if f.endswith('.java'): check(os.path.join(dp, f), assets, a.ns, report, stats)
    for path, ln, tex in sorted(report):
        print(f'ERR MISSING_TEXTURE {os.path.relpath(path)}:{ln} textures/{tex}.png')
    print(f'# texcheck: {len(report)} missing, {stats["checked"]} texture reference(s) checked, '
          f'{stats["skipped"]} not statically resolvable (skipped)')
    sys.exit(1 if report else 0)


if __name__ == '__main__':
    main()
