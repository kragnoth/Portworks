"""Legacy NeoForge handlers -> the 26.1 transfer API, in two passes over a source tree (rewritten in place).

    $M xfer TREE --cp CP --helper com.example.mod.util.Slots [--javac JAVAC]

1. types: IItemHandler(Modifiable) -> ResourceHandler<ItemResource>, IFluidHandler -> ResourceHandler<FluidResource>,
   IEnergyStorage -> EnergyHandler, FluidAction.SIMULATE/EXECUTE -> true/false (the `simulate` flag), handler arrays ->
   Slots.arrayX(n); Capabilities.ItemHandler/FluidHandler/EnergyStorage -> Item/Fluid/Energy; imports added.
2. calls: javac the tree, then rewrite exactly the calls it reports missing on those types into the helper:
   h.getStackInSlot(i) -> Slots.stack(h, i), h.insertItem(i, s, sim) -> Slots.insert(h, i, s, sim), h.fill(f, sim) ->
   Slots.fill(h, f, sim), e.receiveEnergy(n, sim) -> Slots.receive(e, n, sim) ... (tables below).

The helper is the `Slots` shim (tools/modkit/shims/Slots.java: each call is one nested Transaction, committed unless
simulating); copy it in first. Code that implements a handler (a class `implements IItemHandler`) is left for a human:
write it natively (ItemStacksResourceHandler, FluidStacksResourceHandler, SimpleEnergyHandler, or a SnapshotJournal
like the OnCommit / Virtual shims). Run passes again after fixing what javac flags: both are idempotent.
"""
import collections
import os
import re
import subprocess
import tempfile

IMPS = {'ResourceHandler': 'net.neoforged.neoforge.transfer.ResourceHandler',
        'ItemResource': 'net.neoforged.neoforge.transfer.item.ItemResource',
        'FluidResource': 'net.neoforged.neoforge.transfer.fluid.FluidResource',
        'EnergyHandler': 'net.neoforged.neoforge.transfer.energy.EnergyHandler'}
ITEM = {'getSlots': 'slots', 'getStackInSlot': 'stack', 'insertItem': 'insert', 'extractItem': 'extract',
        'getSlotLimit': 'limit', 'isItemValid': 'valid'}
FLUID = {'getTanks': 'tanks', 'getFluidInTank': 'fluid', 'getTankCapacity': 'capacity', 'isFluidValid': 'valid',
         'fill': 'fill', 'drain': 'drain'}
ENERGY = {'receiveEnergy': 'receive', 'extractEnergy': 'extract', 'getEnergyStored': 'stored',
          'getMaxEnergyStored': 'maxStored', 'canReceive': 'canReceive', 'canExtract': 'canExtract'}


def java_files(root):
    return [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs if f.endswith('.java')]


def types_pass(root, helper):
    helper_pkg, helper_cls = helper.rsplit('.', 1)
    changed = []
    for f in java_files(root):
        s = o = open(f, encoding='utf-8').read()
        if re.search(r'\bimplements\b[^{]*\b(IItemHandler|IFluidHandler|IEnergyStorage)\b', s):
            print(f'  left (implements a legacy handler; write it natively): {os.path.relpath(f, root)}')
            continue
        for m in re.finditer(r'new (IItemHandler(?:Modifiable)?|IFluidHandler|IEnergyStorage)\s*\(\s*\)\s*\{|\b(?:extends|new) (ItemStackHandler|FluidTank|EnergyStorage)\b', s):
            ln = s.count('\n', 0, m.start()) + 1
            what = m.group(1) or m.group(2)
            print(f'  rewrite natively: {os.path.relpath(f, root)}:{ln} {what} '
                  '(ItemStacksResourceHandler / FluidStacksResourceHandler / SimpleEnergyHandler, or a SnapshotJournal: OnCommit / Virtual shims)')
        s = re.sub(r'^import net\.neoforged\.neoforge\.(items\.IItemHandler(Modifiable)?|fluids\.capability\.IFluidHandler(\.FluidAction)?|energy\.IEnergyStorage);\n', '', s, flags=re.M)
        s = re.sub(r'\bnet\.neoforged\.neoforge\.items\.(IItemHandler(Modifiable)?)\b', r'\1', s)
        s = re.sub(r'\bnet\.neoforged\.neoforge\.fluids\.capability\.IFluidHandler\b', 'IFluidHandler', s)
        s = re.sub(r'\bnet\.neoforged\.neoforge\.energy\.IEnergyStorage\b', 'IEnergyStorage', s)
        s = re.sub(r'\b(?:IFluidHandler\.)?FluidAction\.SIMULATE\b', 'true', s)
        s = re.sub(r'\b(?:IFluidHandler\.)?FluidAction\.EXECUTE\b', 'false', s)
        s = re.sub(r'\b(?:IFluidHandler\.)?FluidAction (\w+)\b', r'boolean \1', s)
        s = re.sub(r'\bIItemHandler(Modifiable)?\b', 'ResourceHandler<ItemResource>', s)
        s = re.sub(r'\bIFluidHandler\b', 'ResourceHandler<FluidResource>', s)
        s = re.sub(r'\bIEnergyStorage\b', 'EnergyHandler', s)
        s = re.sub(r'new ResourceHandler<(\w+)>\[(\w+)\]', helper_cls + r'.array\1(\2)', s)
        # capability keys: Capabilities.ItemHandler/FluidHandler/EnergyStorage -> Item/Fluid/Energy
        # (item capabilities take an ItemAccess context now: ItemAccess.forStack / forPlayerInteraction; javac flags those)
        s = re.sub(r'\bCapabilities\.ItemHandler\.', 'Capabilities.Item.', s)
        s = re.sub(r'\bCapabilities\.FluidHandler\.', 'Capabilities.Fluid.', s)
        s = re.sub(r'\bCapabilities\.EnergyStorage\.', 'Capabilities.Energy.', s)
        if s == o:
            continue
        m = re.search(r'^package ([^;]+);\n', s, flags=re.M)
        need = [k for k in IMPS if re.search(r'\b' + k + r'\b', s) and f'import {IMPS[k]};' not in s]
        if helper_cls + '.' in s and m and m.group(1) != helper_pkg and f'import {helper};' not in s:
            need.append(None)
        s = s[:m.end()] + '\n' + ''.join(f'import {IMPS[k]};\n' if k else f'import {helper};\n' for k in need) + s[m.end():]
        open(f, 'w', encoding='utf-8').write(s)
        changed.append(f)
    return changed


def _recv_start(line, dot):
    j = dot - 1
    while j >= 0 and line[j] == ' ':
        j -= 1
    end = j + 1
    while j >= 0:
        c = line[j]
        if c in ')]':
            close = {')': '(', ']': '['}[c]
            d = 0
            while j >= 0:
                if line[j] == c:
                    d += 1
                elif line[j] == close:
                    d -= 1
                    if d == 0:
                        break
                j -= 1
            j -= 1
            continue
        if c.isalnum() or c in '_.$':
            j -= 1
            continue
        break
    return j + 1, end


def calls_pass(root, cp, helper, javac):
    helper_cls = helper.rsplit('.', 1)[1]
    files = java_files(root)
    with tempfile.TemporaryDirectory() as tmp:
        lst = os.path.join(tmp, 'files.txt')
        open(lst, 'w').write('\n'.join(files))
        r = subprocess.run([javac, '-proc:none', '-nowarn', '-Xmaxerrs', '100000', '-d', os.path.join(tmp, 'out'), '-cp', cp, '@' + lst],
                           capture_output=True, text=True)
    txt = (r.stderr + r.stdout).split('\n')
    todo = collections.defaultdict(list)
    for i, line in enumerate(txt):
        m = re.match(r'(.+\.java):(\d+): error: cannot find symbol', line)
        if not m or i + 4 >= len(txt):
            continue
        caret, sym, loc = txt[i + 2], txt[i + 3], txt[i + 4]
        ms = re.search(r'symbol:\s+method (\w+)\(', sym)
        if ms and re.search(r'ResourceHandler|EnergyHandler', loc) and '^' in caret:
            for table in (ITEM, FLUID, ENERGY):
                if ms.group(1) in table:
                    todo[(m.group(1), int(m.group(2)))].append((caret.index('^'), ms.group(1), table[ms.group(1)]))
                    break
    n, touched = 0, {}
    for (f, ln), items in todo.items():
        lines = touched.get(f) or open(f, encoding='utf-8').read().split('\n')
        touched[f] = lines
        line = lines[ln - 1]
        for col, name, new in sorted(set(items), reverse=True):
            k = line.find('.' + name + '(', max(0, col - 2))
            if k < 0:
                k = line.rfind('.' + name + '(', 0, col + len(name) + 2)
            if k < 0:
                continue
            a, b = _recv_start(line, k)
            recv = line[a:b]
            if not recv:
                continue
            after = k + len(name) + 2
            line = line[:a] + helper_cls + '.' + new + '(' + recv + ('' if line[after:after + 1] == ')' else ', ') + line[after:]
            n += 1
        lines[ln - 1] = line
    for f, lines in touched.items():
        s = '\n'.join(lines)
        m = re.search(r'^package ([^;]+);\n', s, flags=re.M)
        if m and m.group(1) != helper.rsplit('.', 1)[0] and f'import {helper};' not in s:
            s = s[:m.end()] + f'import {helper};\n' + s[m.end():]
        open(f, 'w', encoding='utf-8').write(s)
    return n, len(touched)
