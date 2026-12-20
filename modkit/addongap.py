#!/usr/bin/env python3
"""modkit addon-gap: which Create / Catnip / Flywheel / Ponder / Registrate classes a Create addon imports that this
port does not have. Run on the addon's 1.21.1 source tree before porting it (or on its 26.1.2 tree while porting).

Output, grouped by the Create system each missing class belongs to:
  MISSING  <class>  <files using it>   (in Create, not ported yet: port it, or switch the feature off)
  NEVER    <class>  <files>            (Flywheel visuals / Ponder / Registrate: no counterpart by design, see
                                        docs/ADDON_GUIDE.md for what to use instead)
Catnip / Flywheel classes that tools/port_imports.py maps to foundation.lib count as available, and so does any
Catnip / Ponder class (the real libraries are dependencies since 6.12.0).
"""
import os
import re
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
JAVA = os.path.join(ROOT, "src", "main", "java")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import port_imports  # noqa: E402

IMPORT_RE = re.compile(r"^import (?:static )?((?:com\.simibubi\.create|net\.createmod|dev\.engine_room\.flywheel|"
                       r"com\.tterrag\.registrate)\.[\w.]+);", re.M)

# no counterpart in the port by design (docs/ADDON_GUIDE.md): prefix -> what to use instead
NEVER = [
    ("com.simibubi.create.foundation.ponder.", "Create's ponder scenes aren't ported yet (allowed, own job): drop the scenes for now"),
    ("com.simibubi.create.infrastructure.ponder.", "Create's ponder scenes aren't ported yet (allowed, own job): drop the scenes for now"),
    ("com.tterrag.registrate.", "no Registrate: DeferredRegister + the AllCTBehaviours / TooltipModifier hooks"),
    ("com.simibubi.create.foundation.data.CreateRegistrate", "no Registrate: DeferredRegister"),
]
# Create classes the port has under another name (a modkit_rules.json rule rewrites them)
RENAMED = {
    "com.simibubi.create.foundation.block.connected.CTModel": "com.simibubi.create.foundation.model.CTBlockStateModel",
}
# Create classes that only exist for Flywheel / the old renderer API: same advice as Flywheel itself
FLYWHEEL_SIDE = re.compile(r"\.(\w*Visual|\w*Instance|AllInstanceTypes|VirtualRenderWorld|SafeBlockEntityRenderer|"
                           r"ContraptionMatrices|\w*Visualizer)$")
FLYWHEEL_REASON = ("the port has no Create visuals yet (allowed): needs a block entity renderer (extract -> submit) "
                   "with SuperByteBuffer; a Flywheel visual may be added on top")


def exists(fqn):
    """True if the class (or the outer class of a nested name / static member) is in the port."""
    parts = fqn.split(".")
    for i in range(len(parts), 2, -1):
        if os.path.exists(os.path.join(JAVA, *parts[:i]) + ".java"):
            return True
        if parts[i - 1][:1].islower():  # package segment reached without a class file
            break
    return False


def system(fqn):
    """Create system a class belongs to, for grouping (content/contraptions, foundation/ponder, ...)."""
    parts = fqn.split(".")
    if fqn.startswith("com.simibubi.create."):
        sub = parts[3:]
        if sub and sub[0] in ("content", "foundation", "api", "infrastructure", "compat", "impl") and len(sub) > 2:
            return "/".join(sub[:2])
        return sub[0] if len(sub) > 1 else "(root)"
    return ".".join(parts[:3])


def main(src):
    uses = defaultdict(set)
    for dirpath, _, files in os.walk(src):
        for f in files:
            if f.endswith(".java"):
                path = os.path.join(dirpath, f)
                for fqn in IMPORT_RE.findall(open(path, encoding="utf-8", errors="replace").read()):
                    uses[fqn].add(os.path.relpath(path, src))
    missing, never, ok = defaultdict(list), defaultdict(list), 0
    for fqn in sorted(uses):
        reason = next((r for p, r in NEVER if fqn.startswith(p)), None)
        if fqn.startswith("com.simibubi.create.") and (exists(fqn) or fqn in RENAMED):
            ok += 1
        elif fqn.startswith(("net.createmod.catnip.", "dev.engine_room.flywheel.lib.")) and port_imports.resolve(fqn):
            ok += 1
        elif fqn.startswith(("net.createmod.catnip.", "net.createmod.ponder.")):
            ok += 1  # real Catnip / Ponder are dependencies (6.12.0)
        elif reason:
            never[reason].append(fqn)
        elif fqn.startswith("com.simibubi.create.") and FLYWHEEL_SIDE.search(fqn):
            never[FLYWHEEL_REASON].append(fqn)
        else:
            missing[system(fqn)].append(fqn)
    n_missing = sum(len(v) for v in missing.values())
    n_never = sum(len(v) for v in never.values())
    print(f"# addon-gap {src}: {len(uses)} Create-side imports, {ok} available, {n_missing} missing, "
          f"{n_never} with no counterpart")
    for sys_name in sorted(missing, key=lambda k: -len(missing[k])):
        print(f"\n## {sys_name} ({len(missing[sys_name])} missing)")
        for fqn in missing[sys_name]:
            print(f"  MISSING {fqn}  [{len(uses[fqn])}] {', '.join(sorted(uses[fqn])[:3])}")
    for reason in sorted(never):
        print(f"\n## {reason}")
        for fqn in never[reason]:
            print(f"  NEVER   {fqn}  [{len(uses[fqn])}] {', '.join(sorted(uses[fqn])[:3])}")
    return 1 if n_missing or n_never else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
