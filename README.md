# Portworks

Tools for porting Minecraft mods between versions, built while porting Create and its addons from NeoForge 1.21.1
to 26.1.2 ([creating-minamalism](https://github.com/kragnoth/creating-minamalism)). Most of it works on **any**
NeoForge mod. The Create-specific parts are marked below.

Snapshot of `tools/` from creating-minamalism (last synced at 25b7adb6, 2026-12-20). That repo is still where development happens for now; this one
gets synced from it.

## Setup

The tools expect to be your project's `tools/` folder (some of them look for `../../modkit_rules.json`, i.e. the
project root):

```bash
git clone https://github.com/kragnoth/Portworks.git tools        # or: git submodule add ... tools
python3 -m venv tools/modkit/.venv && tools/modkit/.venv/bin/pip install -r tools/modkit/requirements.txt
M="tools/modkit/.venv/bin/python tools/modkit/modkit.py"
$M init                                                             # writes modkit.json for your mod
```

You need Java 25 on PATH for the Java helpers (`convert/Resolve.java`, `mapdb/Extract.java`). The old project's
Gradle may need Java 21 (`--java-home`). Local source paths (decompiled Minecraft, reference sources) go in a
gitignored `.modkit_env.sh` (`$M env`).

## What's generic (any mod, 1.21.1 -> 26.1.2)

| Path | What |
|---|---|
| `modkit/mapdb/` | **API map**: every Minecraft / NeoForge member that changed 1.21.1 -> 26.1.2 (removed, private, re-signatured, moved...), with ranked replacements, confidence and evidence; plus the 41k members that did *not* change, and the 26.1.2 class hierarchy. Rebuild from jars: `$M mapdb-build` |
| `modkit/convert/` | **converter**: javac-exact resolution of an old source tree, then map-driven rewrites, structural fixers (recipes, serializers, reload listeners, JEI) and expression templates |
| `modkit/shims/` | drop-in helpers for redesigns with no one-to-one replacement (`ItemKinds`: tools/armor -> data components; `Slots` / `OnCommit` / `Virtual`: transfer API) |
| `modkit/convert/libmoves.json`, `texmoves.json` | Catnip / Ponder / Flywheel class moves and vanilla texture moves 1.21.1 -> 26.1.2, built from the jars (`convert/libmoves.py`), applied by `convert` / `resfix` |
| `modkit/modkit_learned.json`, `learned_ports.json` | rewrites learned from finished ports (Create, Sophisticated*, Mekanism, AE2) |
| `modkit/modkit.py` | the CLI: `map`, `convert`, `oldcp`, `errcount`, `resfix`, `xfer`, `check`, `lang`, `traps`, ... (all of them: `modkit/MODKIT.md`) |
| `stagekit.py`, `stage_build.sh`, `docs/STAGED.md` | idempotent apply scripts for staged hand-off jobs: a job's edits to shared files are scripted inserts, so jobs merge in any order |
| `texcheck.py`, `dev/` | texture-reference checker, small dev helpers |
| `docs/PORTING_NOTES.md` | 26.1.2 API facts and traps found while porting (save/load, rendering, events, no mixins, ...) |

### Port a mod

```bash
$M oldcp /path/to/mod-1.21.1 --out /tmp/oldcp.txt --java-home /usr/lib/jvm/java-21-openjdk-amd64
$M convert /path/to/mod-1.21.1/src/main/java --out /tmp/ported --cp @/tmp/oldcp.txt
$M oldcp /path/to/mod-26.1.2 --out /tmp/newcp.txt
$M errcount /tmp/ported --cp @/tmp/newcp.txt
$M resfix /path/to/mod-26.1.2/src/main/resources
$M xfer /tmp/ported --cp @/tmp/newcp.txt --helper com.example.mod.util.Slots   # legacy item/fluid/energy handlers
grep -rn "// PORT?" /tmp/ported      # needs a decision (candidates + confidence in the comment)
grep -rn "// PORT~" /tmp/ported      # applied below 0.90: glance at it
$M map Entity.hurt Inventory.items ResourceLocation
```

`/tmp/ported/PORT_REPORT.md` lists every flag and every applied edit. Results with the tools alone: Hallmarked
456 -> 163 javac errors, Workbench Wisdom 192 -> 82 (both finished by hand to a clean build in one session).

What the tools don't do: redesigns with no one-to-one member (e.g. `IItemHandler` -> the transfer API, NBT ->
`ValueInput` / `ValueOutput` bodies, villager trades -> data). `$M map` says "no replacement found" for those and
names the vanilla callers to read.

## Create-specific

| Path | What |
|---|---|
| `modkit/portdata/` | `convert` drafts of every unported Create 6.0.11 class (`$M draft <Class>`) and per-class API-change data (`$M needs <Class>`) |
| `modkit/addongap.py`, `docs/ADDON_GUIDE.md` | what a Create addon needs that the port lacks (`$M addon-gap`) |
| `modkit/portfix.py`, `render_port.py`, `register.py`, `wiring.py` | Create-port rewrites, renderer porting, registry wiring checks |
| `port_imports.py`, `libs/fetch.sh`, `fly/fetch.sh` | Catnip / Ponder / Flywheel import mapping and source fetchers |
| `examples/create/` | the creating-minamalism `modkit.json` and `modkit_rules.json` (regex rules for GUI / events / patterns the map can't express) |

Some docs link to files in creating-minamalism (`docs/AGENT_GUIDE.md`, handoff folders). They still make sense
read alone.

## License

MIT (see `LICENSE`). `modkit/portdata/` contains converted Create code under Create's MIT license.
