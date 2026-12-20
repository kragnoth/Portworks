#!/usr/bin/env python3
"""Rewrite Catnip / Flywheel imports in Java files ported from Create to the port's own replacements.

Usage:
    python3 tools/port_imports.py [--dry-run] FILE_OR_DIR...

For each file:
  * imports of net.createmod.catnip.* classes we have a replacement for are rewritten
    (explicit table below, then any class of the same simple name under foundation/lib);
  * imports with no replacement stay as they are: the port depends on the real Catnip / Ponder / Flywheel (6.12.0).
    Catnip 26.1.2 moved its classes under api / api.client, so the import is rewritten to the library's 26.1.2 name
    (found by simple name in the sources from bash tools/libs/fetch.sh, $MODKIT_LIBS) and reported as "lib";
    no unique match is reported as "missing";
  * member uses of replaced classes (Foo.bar) that our class doesn't declare are reported as "unknown member",
    a cheap way to spot API the white-room replacement still lacks.

See docs/catnip-replacements.md for the mapping and the known differences.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAVA = os.path.join(ROOT, "src", "main", "java")
PKG = "com.simibubi.create"
LIB = os.path.join(JAVA, *PKG.split("."), "foundation", "lib")

# Catnip / Flywheel class -> our class (fully qualified). Classes found by simple name under foundation/lib
# need no entry here.
EXPLICIT = {
    "net.createmod.catnip.data.Iterate": f"{PKG}.foundation.utility.Iterate",
    "net.createmod.catnip.lang.LangBuilder": f"{PKG}.foundation.utility.LangBuilder",
    "net.createmod.catnip.placement.IPlacementHelper": f"{PKG}.foundation.placement.IPlacementHelper",
    "net.createmod.catnip.placement.PlacementHelpers": f"{PKG}.foundation.placement.PlacementHelpers",
    "net.createmod.catnip.placement.PlacementOffset": f"{PKG}.foundation.placement.PlacementOffset",
    "net.createmod.catnip.item.ItemHelper": f"{PKG}.foundation.item.ItemHelper",
    "dev.engine_room.flywheel.lib.model.baked.PartialModel": f"{PKG}.AllPartialModels.Partial",
    "net.createmod.catnip.lang.Lang": f"{PKG}.foundation.utility.Lang",
    # Catnip nests OutlineParams in Outline; the port's placeholder nests it in Outliner
    "net.createmod.catnip.outliner.Outline.OutlineParams": f"{PKG}.foundation.lib.outliner.Outliner.OutlineParams",
    # Flywheel's PoseStack transform API (adapted into foundation.lib.transform before Flywheel was a dependency; kept so ported code matches the existing renderers)
    **{f"dev.engine_room.flywheel.lib.transform.{c}": f"{PKG}.foundation.lib.transform.{c}"
       for c in ("TransformStack", "PoseTransformStack", "Transform", "Affine", "Rotate", "Scale", "Translate")},
}


def lib_classes():
    found = {}
    for dirpath, _, files in os.walk(LIB):
        for f in files:
            if f.endswith(".java") and f != "package-info.java":
                rel = os.path.relpath(os.path.join(dirpath, f[:-5]), JAVA)
                found[f[:-5]] = rel.replace(os.sep, ".")
    return found


LIB_CLASSES = lib_classes()
LIBS = os.environ.get("MODKIT_LIBS", "/home/claude/src/createmod-libs")
LIB_ROOTS = [os.path.join(LIBS, d) for d in ("catnip-neoforge", "ponder-neoforge", "flywheel-neoforge")]


def lib_index():
    """simple class name -> [fully qualified names] in the fetched library sources ({} if not fetched)."""
    idx = {}
    for r in LIB_ROOTS:
        for dirpath, _, files in os.walk(r):
            for f in files:
                if f.endswith(".java") and f != "package-info.java":
                    idx.setdefault(f[:-5], []).append(os.path.relpath(os.path.join(dirpath, f[:-5]), r).replace(os.sep, "."))
    return idx


LIB_INDEX = lib_index()


def to_library(fqn):
    """Map a Create 1.21.1 Catnip / Ponder / Flywheel name to the 26.1.2 library's, or None.

    Catnip 26.1.2 moved its classes under api / api.client (net.createmod.catnip.gui.ScreenOpener ->
    net.createmod.catnip.api.client.gui.ScreenOpener); the class is found by simple name, preferring the candidate
    whose package ends with the old sub-package."""
    parts = fqn.split(".")
    for i in range(len(parts), 2, -1):
        if not parts[i - 1][:1].isupper():
            continue
        pkg, simple, tail = parts[:i - 1], parts[i - 1], parts[i:]
        cands = LIB_INDEX.get(simple, [])
        if ".".join(parts[:i]) in cands:
            return fqn
        sub = ".".join(pkg[3:])  # after net.createmod.catnip / dev.engine_room.flywheel
        best = [c for c in cands if c.rsplit(".", 1)[0].endswith(sub)] if sub else []
        best = best or [c for c in cands if c.startswith(".".join(pkg[:3]))]
        if len(best) == 1:
            return ".".join([best[0]] + tail)
        return None
    return None


IMPORT_RE = re.compile(r"^import (static )?((?:net\.createmod\.(?:catnip|ponder)|dev\.engine_room\.flywheel)\.[\w.]+);", re.M)


def resolve(fqn):
    """Map a Catnip/Flywheel name (class, nested class or static member) to ours, or None."""
    parts = fqn.split(".")
    # longest known prefix wins: handles nested classes (LerpedFloat.Chaser) and static members
    for i in range(len(parts), 0, -1):
        head, tail = ".".join(parts[:i]), parts[i:]
        if head in EXPLICIT:
            return ".".join([EXPLICIT[head]] + tail)
        if head.startswith("net.createmod.catnip.") and parts[i - 1] in LIB_CLASSES:
            return ".".join([LIB_CLASSES[parts[i - 1]]] + tail)
    return None


def declared_members(fqn):
    cls = fqn.split(".")
    for i in range(len(cls), 0, -1):
        path = os.path.join(JAVA, *cls[:i]) + ".java"
        if os.path.exists(path):
            return set(re.findall(r"\b(\w+)\s*(?:\(|=|;)", open(path, encoding="utf-8").read()))
    return None


def process(path, dry_run):
    src = open(path, encoding="utf-8").read()
    missing, unknown, lib = [], [], []

    def repl(m):
        static, name = m.group(1) or "", m.group(2)
        ours = resolve(name)
        if ours is None:
            new = to_library(name) if LIB_INDEX else None
            if new is None:
                missing.append(name + ("" if LIB_INDEX else " (library sources not fetched: bash tools/libs/fetch.sh)"))
                return m.group(0)
            lib.append(name if new == name else f"{name} -> {new}")
            return f"import {static}{new};"
        return f"import {static}{ours};"

    out = IMPORT_RE.sub(repl, src)

    for m in re.finditer(r"^import ([\w.]+);", out, re.M):
        name = m.group(1)
        if not name.startswith(PKG + ".foundation.lib."):
            continue
        simple = name.rsplit(".", 1)[1]
        members = declared_members(name)
        if members is None:
            continue
        for use in sorted(set(re.findall(rf"\b{simple}\.(\w+)", out))):
            if use not in members and not use[0].isupper():
                unknown.append(f"{simple}.{use}")

    rel = os.path.relpath(path, ROOT)
    if out != src and not dry_run:
        open(path, "w", encoding="utf-8").write(out)
    for name in lib:
        print(f"{rel}: lib {name}")
    for name in missing:
        print(f"{rel}: missing {name}")
    for name in unknown:
        print(f"{rel}: unknown member {name}")
    return out != src


def main(argv):
    dry_run = "--dry-run" in argv
    targets = [a for a in argv if a != "--dry-run"] or [JAVA]
    changed = 0
    for t in targets:
        files = [t] if t.endswith(".java") else [
            os.path.join(d, f) for d, _, fs in os.walk(t) for f in fs if f.endswith(".java")]
        for f in sorted(files):
            changed += process(f, dry_run)
    print(f"{'would change' if dry_run else 'changed'}: {changed} file(s)")


if __name__ == "__main__":
    main(sys.argv[1:])
