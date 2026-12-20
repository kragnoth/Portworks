"""Small edit helpers used by agents: edit(path, [(old, new), ...]) exact replace (fails if missing),
add_imports(path, [fqn, ...]) adds and re-sorts imports in the port's grouping, resort(path)."""
import re
def edit(p, pairs):
    s=open(p).read()
    for a,b in pairs:
        if a not in s: raise SystemExit(f"MISSING in {p}: {a[:80]}")
        s=s.replace(a,b,1)
    open(p,'w').write(s)

def add_imports(p, imps):
    s=open(p).read()
    existing=set(re.findall(r'^import (?:static )?([\w.]+);', s, re.M))
    new=[i for i in imps if i not in existing]
    if not new: return
    # collect all imports, rebuild sorted block
    lines=s.split('\n')
    first=next(i for i,l in enumerate(lines) if l.startswith('import '))
    last=max(i for i,l in enumerate(lines) if l.startswith('import '))
    block=[l for l in lines[first:last+1] if l.startswith('import ')]
    block+= [f'import {i};' for i in new]
    statics=sorted({l for l in block if l.startswith('import static')})
    normal=sorted({l for l in block if not l.startswith('import static')})
    def grp(l):
        n=l[7:]
        if n.startswith('java'): return 0
        if n.startswith('org') or n.startswith('it.') : return 1
        if n.startswith('com'): return 2
        return 3
    out=[]
    if statics: out+=statics+['']
    g=None
    for l in sorted(normal,key=lambda l:(grp(l),l.rstrip(';'))):
        if g is not None and grp(l)!=g: out.append('')
        g=grp(l); out.append(l)
    lines=lines[:first]+out+lines[last+1:]
    open(p,'w').write('\n'.join(lines))

def resort(p):
    add_imports(p,['java.lang.Object'])
    s=open(p).read().replace('import java.lang.Object;\n','')
    open(p,'w').write(s)
