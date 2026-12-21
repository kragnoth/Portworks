# modkit - static checks + porting helpers for NeoForge mod projects (LLM hand-off sheet)

Purpose: catch what `./gradlew runClient` would catch (wrong overrides/signatures, missing members/imports, broken
assets/recipes/tags) in ~1 s without a JDK, and automate the repetitive parts of porting. Works on any NeoForge
mod (1.21.x / 26.x): it reads the Minecraft + NeoForge SOURCES you point it at. Python 3.10+.

## Setup (once per project)
```
pip install -r tools/modkit/requirements.txt          # tree-sitter, tree-sitter-java
cp tools/modkit/modkit.example.json modkit.json       # edit: namespace, base_package, lib_sources, target
export MODKIT_MC=<decompiled/unpacked Minecraft source root: dir containing net/ and com/>
export MODKIT_NEO=<NeoForge java source root(s) merged: dir containing net/neoforged/>   # src/main/java (+ src/client/java)
export MODKIT_NEO_PATCHES=<NeoForge patches/ dir>      # optional; stops false "missing method / field" on patched MC classes
python3 tools/modkit/modkit.py selftest                # must print PASS; if FAIL, lib_sources are wrong
```
Or, with a ready env file (the hand-off kit's `env.sh`): `python3 tools/modkit/modkit.py env /path/env.sh` once. It
writes `.modkit_env.sh` (gitignored) in the project root; every later run reads it (also `MODKIT_ENV_FILE`, or the
`env_files` list in modkit.json), so new shells need no `source` / exports. `modkit env` alone prints the resolved
`MODKIT_*` paths and flags missing ones.
`modkit.py init` writes a starter modkit.json. `"env_defaults": {"MODKIT_MC": "/path", ...}` in modkit.json fills
unset env vars (relative paths from the config dir), so a project with a fixed source layout needs no exports. Config keys: namespace, java_roots, resource_roots (also generated),
lib_sources (any number of source dirs incl. other mods), neo_patches, base_package, target, cache_dir; porting only:
ref_java, ref_resources, ref_namespace; version migration: old_lib_sources, old_neo_patches (OLD Minecraft+NeoForge sources;
NeoForge old sources: `git clone --depth 1 -b 1.21.1 https://github.com/neoforged/NeoForge`, java in src/main/java, patches in patches/), learned_file. Paths may use $ENV. Index cache = `cache_dir` (auto-invalidated on change).
Run from anywhere under the project (modkit.json is found upward) or `--cfg path`.

## Commands (output: one line per finding `ERR|WRN CODE file:line message`; exit 1 if any ERR; `--max N`)
| cmd | does |
|---|---|
| `check` | imports + sig + assets + holders (Holder-typed static fields like `SoundEvents.ITEM_BREAK` passed to `*Sound(` without `.value()`) + lang + traps + json validity. Run before every delivery. |
| `traps [FILES]` | (also in `check`) TRAP: code that compiles but is wrong, from `modkit_rules.json` entries marked `"check": true` (e.g. `axismap_flag`: a Direction passed to an axis-keyed shape map returns null). Add `"check": true` to a flag-only rule to make it a lint. |
| `lang [--copy [--into FILE]]` | WRN LANG_MISSING: lang keys the Java code uses (`CreateLang.translate("x")`, `.translate("x")` -> `<namespace>.x`; `Component.translatable("full.key")`) that `en_us.json` lacks, marked when the reference has them; `--copy` appends those (file formatting kept), `--into FILE` to a staged job's lang file instead. Literal keys only (`"boiler." + label` is not seen). |
| `env [PATH]` | links an env file (writes `.modkit_env.sh`) / shows the `MODKIT_*` paths in use. If the linked paths are not on this machine, `sig` and `wiring` (and so `check`) report one `ERR SKIPPED` line instead of false `UNRESOLVED` / recipe findings: run `env` again. |
| `sig [files] [--only CODE,..]` | Java signature check (below). Whole project <1 s. |
| `imports [files]` | UNRESOLVED_IMPORT (class/package indexed but class missing, incl. nested classes of a missing class; static members too), WRN UNUSED_IMPORT. Packages not indexed (mojang serialization, neoforged bus/fml) are skipped, not errors. |
| `assets` | registry scan -> checks blockstate/item model/loot/lang for every registered block+item, model parents, textures, OBJ+MTL, recipes (ids, tags, types), tag entries, lang keys. |
| `port-data --kinds recipe[,tags,loot_table,..] [--glob GLOBS|RE] [--assume NAME..] [--optional-missing] [--copy --convert --force]` | classifies ref-mod data files portable/blocked by items not in the project (`--optional-missing`: tags with unported entries are written with those entries `required: false` instead of being blocked); prints blocker histogram "item: blocked / unlocked-if-added" = what to port next; `--copy` writes portable ones (`--glob`: comma-separated shell globs like `*chassis*,*sail*`, or a regex; `--convert` rewrites ingredient objects to 26.x strings, remaps namespace). |
| `port-assets NAME.. [--loot] [--force] [--sound ID..] [--particle ID..]` | copies blockstate/item def/models(+parents)/textures (+ their `_connected` CT sheets)/OBJ+MTL/lang for blocks/items from the ref mod, remapping namespace. `--sound`: the `sounds.json` entries (appended, file formatting kept), their `.ogg` files and subtitle keys. `--particle`: `particles/<id>.json` and the `textures/particle` sprites it lists. |
| `scope CLASS.. [--depth 2] [--ignore RE] [--all]` | import-closure of ref classes: which are PORTED/MISSING (+lines), external libs needing replacements, `AllX.MEMBER`/config refs the project lacks. Registry classes (`AllFoo`) are checked member-wise, not traversed. |
| `xform FILE.. [--out DIR\|--inplace]` | mechanical 1.21.1->26.1 rewrites (see RULES in modkit.py; extend via modkit_rules.json `[{id,regex,repl,note,imports?}]`; `imports` are added when the rule rewrites something); prints REVIEW lines for things needing hands. |
| `learn [--pair OLD NEW]..` | harvests renames, class moves, call rewrites and override changes from finished ports (see below); commit the output. |
| `port CLASS.. [--into DIR] [--force]` | migrate + xform + import rewrite + portfix (typed receivers e.g. ProcessingInventory, strips contraption / ponder / JEI-animation methods, Catnip packets -> NeoForge payloads, auto imports, dead imports) + renderer conversion (`render_port.py`: renderSafe -> extract / state / submit) -> drafts at their package paths + one fix list (`~` lines = what was done automatically). |
| `register [IDS..] [--apply] [--tag M3] [-v]` | registry wiring from Create's Registrate entries for every AllBlocks / AllItems / AllBlockEntityTypes / AllPartialModels / AllRecipeTypes / AllSoundEvents / AllConfigs member the project references but lacks (only for classes already ported): block + item + creative tab + mineable tags + stress + model render_type, block entity + renderer + capabilities, partials, recipe type + client sync, sounds (+ port-assets --sound), config value + accessor, payloads in AllPackets. Dry run unless --apply; untranslatable parts as TODO. |
| `task ID [--dry] [--deps RE] [--skip RE] [--force]` | a hand-off job end to end: install `handoff/ID`, port the task's own classes (scope d0, live: already-ported ones skipped), register --apply, lang --copy, check; lists dependency classes to decide on (`--deps` adds them). |
| `wiring` | (also in `check`) RECIPE_SYNC / RECIPE_JEI: recipe types Create shows in JEI must be synced and have a category; TICKER_OVERRIDE: a `getTicker` override that re-adds a tick (IBE ticks both sides); IBE_TICK_SIDE: IBE itself made one-sided. |
| `migrate FILE.. [--out DIR]` | for original-version files: lists every break against the NEW sources (class/import gone, member gone, override signature changed) with ranked replacement candidates `[score reason]`, old vs new signatures, and `learned xN` hits. `--out` writes copies with only high-confidence 1:1 renames applied (unique same-signature rename, learned x>=2, class moved package). Needs `old_lib_sources`. |
| `release [--bump patch\|minor\|major] [--zip out.zip]` | bump `mod_version` in gradle.properties; zip project minus build/.git/.gradle/run. |
| `selftest` | verifies tool + sources wired correctly. |
| `api TYPE\|Type.member.. [--grep RE] [--inherited] [--fields] [--no-ctors]` | compact member list (ctors, methods with access (shown unless public), param types and line, fields; NeoForge-patched names) of any indexed type, simple or FQN name. Replaces opening a 3000-line MC source to find one signature. |
| `convert SRC --out DIR --cp @cp.txt [--min 0.75]` | whole old-version source tree -> converted temp tree + `PORT_REPORT.md`: javac-exact resolution of every reference + mapdb edits by confidence + xform rules; leftovers marked `// PORT?` for the LLM. Start a port here. |
| `addon-gap SRC` | Create addons: every Create / Catnip / Flywheel / Ponder / Registrate class the addon's source imports that the port lacks, grouped by Create system (`MISSING` = not ported yet; `NEVER` = no counterpart by design, with what to use instead). Catnip / Ponder classes count as available (real libraries since 6.12.0; `tools/port_imports.py` maps their imports). Run it before porting an addon; see `docs/ADDON_GUIDE.md`. |
| `needs Class.. [--grep] [--top N]` | stored per-class API-change data (`portdata/*.jsonl.gz`, built by `convert/usage.py REFS SRC OUT --summary MD --ported DIR`): changed members/classes a class of an indexed mod (Create 1.21.1) uses, with lines and replacements. |
| `draft Class.. [--out DIR] [--report]` | extract the stored `convert` draft of an unported class (`portdata/*-drafts.tar.gz`). Applies today's xform rules (`--no-xform` to skip). |
| `resfix RESOURCES [--dry]` | 26.1 resource fixes in place: recipe ingredient objects -> strings / `"#tag"`, item definitions (`assets/<ns>/items/*.json`) for item models that lack one, moved vanilla texture paths, loot modifier index removed, fluid_container bucket models. |
| `xfer TREE --cp CP --helper PKG.Slots` | legacy IItemHandler / IFluidHandler / IEnergyStorage code -> transfer API in place (types, capability keys, then the calls javac reports -> `Slots.*`); lists handler implementations to write natively. |
| `oldcp PROJECT --out cp.txt [--java-home J]` | compile classpath of a Gradle/ModDevGradle project (runs `createMinecraftArtifacts` first) for `convert --cp` / `errcount --cp`. |
| `add-import FILE FQN.. [--dry]` | inserts imports at their sorted place in the matching group (java / org / com / rest) and moves nothing else; for hand edits to shared files (registries, `Create`, `AllPackets`), where `tidy-imports` would churn. |
| `tidy-imports FILE.. [--dry]` | after hand edits: drops duplicate and unused imports (javadoc `{@link}` counts as a use) and groups them static / java / org / com / rest, sorted. Doesn't add missing ones. Run it on the task's own files, not on shared registries (import churn there makes parallel merges conflict). |
| `errcount SRC --cp @cp.txt` | javac the tree against a classpath: total errors, kinds, missing symbols (measures a conversion). Needs a JDK 25 javac: uses `javac` on PATH if it is 25+, else Gradle's `~/.gradle/jdks/*25*` (after `oldcp`), else `--javac`. |
| `map Member.. [--top N] [--min C]` | what replaced a 1.21.1 member in 26.1.2, from the permanent mapdb: ranked candidates with confidence 0-1, evidence (`callsite n/m`, signature, body overlap) and a vanilla example caller. Try this before `api` or reading sources. |
| `mapdb-build --old JARS --new JARS --label A->B` | rebuild the API map from compiled jars (~13 s, no tokens). |
| `brief [--missing] [--commits N] [--entries N]` | project snapshot for a cold LLM: versions, registry counts, recipe types in data, reference blocks/items not registered (list with `--missing`), git log, CHANGELOG titles. |
| `refdiff FILE..` | diff of a ported file vs the reference file at the same package path, imports/comments/whitespace stripped: only what the port changed. |
| `fly REGEX [--show \| --copy DIR]` | searches the pinned Create-Fly snapshot (`fly_root`, fetch with `tools/fly/fetch.sh`): Create already on MC 26.1.2 (Fabric), plus embedded Catnip / Ponder / Flywheel. For those three read the real NeoForge sources instead (`bash tools/libs/fetch.sh`, `$MODKIT_LIBS`); they are the port's dependencies since 6.12.0. Lists matches under their original package names; `--show` prints the file with packages mapped back (`net.createmod.catnip/ponder`, `dev.engine_room.flywheel`, `com.simibubi.create`); `--copy DIR` writes it there and lists the Fabric imports to replace. |
| `install DIR [--rm]` | merges a staged resource tree (from `port-assets/port-data --out`) into the project: copies new files, merges `lang/en_us.json` and `sounds.json` keys, lists conflicts (never overwrites); `--rm` deletes DIR when clean. |

`port-assets` and `port-data` take `--out DIR`: write into DIR (laid out like a resource root) instead of the
project, skipping files the project already has. Use it to stage hand-off jobs. Registry scan also follows one level
of helper methods (`cube(root, "cut_x")` -> `BLOCKS.registerBlock(id, ...)`, including `prefix + id + "suffix"`).
Project xform rules: `modkit_rules.json` next to modkit.json (`[{id, regex, repl|null, note}]`, null = REVIEW flag).

## sig codes (jx.py) - precision over recall
- OVERRIDE: `@Override` matches no supertype method (name / param count / param types; generics wild). Shows candidates.
- NO_MEMBER: `X.m()`, `x.m()`, `X.FIELD` where X's type is known and member absent (shows similar names).
- ARITY: method exists, wrong arg count. CTOR: `new X(n args)` with no matching constructor.
- UNRESOLVED: type/annotation name not imported, not in package, not java.lang.
- OVERRIDE_ACCESS: an override narrower than what it overrides (`protected` over a `public` method; the access
  of every matching supertype method counts, e.g. `SimpleAnimatedParticle` widens `Particle.getLightCoords`).
- OVERRIDE_RETURN: an override's generic return type doesn't fit, with the supertype's type parameters bound down
  the extends / implements chain: a block extending a class that implements `IBE<A>` must return
  `BlockEntityType<? extends A>` (or a subtype) and `Class<A>`.
- UNRESOLVED_NAME: an ALL_CAPS name used as a value that is no local, no field / constant of the class, its
  supertypes or outer classes, no static import and no type (a property constant the target class doesn't have,
  e.g. `WATERLOGGED` on a block without it). Only reported when every hierarchy involved is indexed; anonymous and
  enum-constant bodies are skipped.
Types are inferred from declared locals/params/fields, `var`, casts, `new`, method return types, chains.
Skipped silently (no finding): unknown receiver type, lambda params, anonymous class bodies, supertypes not
indexed (JDK classes except a few functional interfaces), members added by NeoForge patches (patch scan, incl. record components such as `BakedQuad.bakedNormals`) or
`I<X>Extension`/`<X>Extension` interfaces. Hence 0 findings != proven correct; it removes the cheap error class.
Not checked: argument TYPES, generics (beyond OVERRIDE_RETURN), access of calls / field reads, lower-case names,
definite assignment, resources not named in Java strings.

## Typical workflows
- Porting a feature: `scope <RefClass.java> --ignore 'advancement|contraption'` -> port classes -> `xform` ref file to
  get a first draft -> edit -> `sig` + `imports` -> `port-assets <names>` -> `port-data --kinds recipe --copy --convert`
  -> `assets` -> `check` -> `release --bump minor --zip out.zip`.
- What to port next: `port-data --kinds recipe` and read the blocker histogram (top item unlocks most content).
- Fixing a wrong 26.x API call: `sig` prints the real candidates; open the MC/NeoForge source for the class named.

## mapdb: permanent old->new API map (check here before reading sources)

Curated corrections live in `mapdb/overrides.json` (loaded first, survive rebuilds).
`tools/modkit/mapdb/` classifies every Minecraft / NeoForge member that vanilla or NeoForge code uses, between 1.21.1
and 26.1.2, with a confidence 0-1 and the evidence. Built once from the compiled jars, so agents look things up
instead of re-deriving them. Status per member (`used by N` = how many vanilla/NeoForge methods referenced it):
`removed`, `private`, `deprecated` (newly), `callers_moved` (still exists, but Mojang/NeoForge moved their own calls
to the candidate: migrate too), `inherited` (now on a supertype, e.g. `TypedInstance.is`: usually compiles as is),
`resignatured` (same name and arity, types changed), and `unchanged` (in `*.same.tsv.gz`, 41k used members) - so
"unchanged" is a real answer. Class renames are detected by member overlap (`ResourceLocation` -> `Identifier`,
`MobSpawnType` -> `EntitySpawnReason`, `ClickType` -> `ContainerInput`), and moves by name.

```
python3 tools/modkit/modkit.py map Entity.hurt Inventory.items registryOrThrow
Entity.hurt(DamageSource, float) -> boolean   (evidence: 30 callers)
    0.72  Entity.hurtServer(ServerLevel, DamageSource, float) -> boolean   [callsite 14/30 e.g. DamageCommand.damage]
    0.60  Entity.hurt(DamageSource, float) -> void   [same name, new signature; callsite 10/30; target deprecated]
```

Evidence kinds (they add up when they agree):
* **callsite n/m** - of the m vanilla/NeoForge methods that called the old member, n call the candidate instead in
  26.1.2. The strongest signal: Mojang and NeoForge ported their own code.
* **same name, new signature** - the class (or a supertype) kept the name with different parameters/return.
* **body overlap x%** - a new member of the same class references the same things (renames: getHolder -> get).
* **target deprecated** - candidate exists but is @Deprecated in 26.1.2 (-0.25).
* class rows: a class that vanished, matched to a same-named class elsewhere by member overlap (package moves).

No candidate = removed or redesigned (events turned into data, IItemHandler -> transfer API): look at the old
callers' new code. `migrate` (and so `port`) uses the map automatically; with `same arity` and >= 0.90 it applies
the rename. `MODKIT_NO_MAPDB=1` turns it off for comparison.

Rebuild for another version pair (seconds, no tokens; needs java + an ASM jar, found in `~/.gradle` automatically):
`modkit mapdb-build --old <old patched MC+Neo jars> --new <new jars> --label 1.21.1->26.1.2`. The patched jars come
from `./gradlew createMinecraftArtifacts` in any project on that version (`build/moddev/artifacts/`); for 26.1 add
NeoForge's `neoforge-<ver>-universal.jar` from the Gradle cache (the 1.21.1 patched jar already contains NeoForge).

## convert: old-version file tree -> converted temp tree for an LLM to finish
```
python3 tools/modkit/modkit.py convert <old src/main/java> --out /tmp/ported --cp @old_classpath.txt [--min 0.75]
```
1. `convert/Resolve.java` compiles the tree against the OLD classpath with javac (attribution only) and walks every
   method: each Minecraft/NeoForge reference gets its exact declaring class + descriptor, spans, receiver type,
   arguments and the variables in scope; overrides, imports and type uses too. Lambdas/generics are exact.
2. `convert/convert.py` looks each one up in the mapdb by exact key and edits by confidence: renames, class renames
   (types + imports), field -> accessor, statics moved to another class (+ import), added parameters filled from a
   variable of that type in scope (or `(ServerLevel) level`), dropped parameters, override renames. It only rewrites
   code that would not compile (removed / private / resignatured); members that still work but vanilla abandoned
   (`callers_moved`, `deprecated`) are flagged, never rewritten.
3. `convert/structural.py` fixers for redesigns with a fixed shape: classes implementing `Recipe<>` (assemble,
   concrete getSerializer/getType, placementInfo / recipeBookCategory / showNotification / group, methods no longer on
   Recipe lose @Override), anonymous `RecipeSerializer` -> record, `SimpleJsonResourceReloadListener` (codec +
   FileToIdConverter), JEI 19 -> 29 (only in files importing JEI's RecipeType), BlockBehaviour `updateShape` /
   `neighborChanged` override headers; from the Tarbound port (M1): Catnip / Ponder / Flywheel package moves
   (`libmoves_26_1`, table `convert/libmoves.json`), screen input events / modifier keys / 2D pose
   (`screen_input_26_1`), `DeferredRegister.register(id, () -> new X(new Item.Properties()))` -> `registerItem` /
   `registerBlock` (`registration_ids_26_1`), Jade data + component providers split (`jade_split_26_1`), BlockEntity
   `saveAdditional` / `loadAdditional` / `removeComponentsFromTag` -> ValueOutput / ValueInput with the plain put/get
   calls (`be_save_26_1`), `appendHoverText` List -> Consumer (`tooltip_26_1`), Ponder tag icon note (`ponder_26_1`).
   `convert/templates.json`: expression
   templates for exact old members with no 1:1 replacement (`Ingredient.getItems()` -> `items()...toArray`).
4. The `modkit_rules.json` / built-in xform rules run on the result, on code only (`// PORT` notes are kept apart and
   dropped where a rule fixed the line; `--no-xform` to skip). `xform` outside this repo now loads these shared rules.

Resources: `modkit resfix <src/main/resources>` (recipe ingredients -> strings / `"#tag"`, missing
`assets/<ns>/items/<name>.json` item definitions, vanilla textures that moved folder (`convert/texmoves.json`, e.g.
`entity/enchanting_table_book` -> `entity/enchantment/...`), the obsolete `global_loot_modifiers.json` index removed,
`neoforge:fluid_container` bucket models -> bucket + fluid mask layer with a tint to set). Shared helpers for redesigns:
`tools/modkit/shims/` (ItemKinds: ArmorItem/TieredItem/Tiers -> data components; Slots / OnCommit / Virtual:
transfer API).

Legacy item / fluid / energy handlers: `modkit xfer <tree> --cp @new_cp.txt --helper <pkg>.Slots` (after `convert`,
with `shims/Slots.java` copied to that package). Pass 1 retypes `IItemHandler` / `IFluidHandler` / `IEnergyStorage` to
`ResourceHandler<ItemResource>` / `ResourceHandler<FluidResource>` / `EnergyHandler`, `FluidAction` to the simulate
flag and the capability keys (`Capabilities.Item / Fluid / Energy`); pass 2 compiles and rewrites exactly the calls
javac reports into `Slots.*` (one nested transaction each, committed unless simulating). It lists every class that
implements a legacy handler, anonymous or `ItemStackHandler` / `FluidTank` subclass: write those natively
(`ItemStacksResourceHandler`, `FluidStacksResourceHandler`, `SimpleEnergyHandler`, or a `SnapshotJournal` that applies
its change on commit, as the OnCommit / Virtual shims and AE2's 26.1 branch do). Idempotent: run it again after fixes.

Rebuilding the library tables after a library or Minecraft update:
`python3 tools/modkit/convert/libmoves.py build tools/modkit/convert/libmoves.json --old <1.21.1 Ponder/Flywheel jars> --new <26.1 Catnip/Ponder/Flywheel jars>`;
`texmoves.json` comes from `libmoves.build_textures(<1.21.1 client-extra jar>, <26.1 patched MC jar>)`.

Output: the converted tree + `PORT_REPORT.md` (flags by confidence, then every applied member edit). In the code,
`// PORT? 0.72 old -> candidate [why]` = left for the LLM; `// PORT~ 0.81 applied rename: a -> b (check)` = applied
below 0.90, glance at it. Grep `// PORT` and fix only those lines.

Old classpath: in a Gradle project on the old version add
`tasks.register('printCp') { doLast { println sourceSets.main.compileClasspath.asPath } }` and save the output
(needs `./gradlew createMinecraftArtifacts` once for the patched MC jar).

Results (tool only, javac errors against 26.1.2): Hallmarked 456 -> 172 (84 files); Workbench Wisdom 192 -> 82 (29
files, 5 s; finished by hand to a clean build in one session, see its `docs/PORT_26.1.2.md`). Earlier Hallmarked run: 456 -> 196 (xform rules alone: 231;
convert alone: 219), 291 flagged lines, 0 wrong edits found in the audit of the 101 member edits. What is left is
redesign (TieredItem/ArmorItem -> components, VillagerTradesEvent, GuiGraphics, NBT -> ValueIO overrides).
Tarbound (160 files, against the Slagworks classpath): 765 -> 572 with the M1 fixers (was 765 with the tools before
them); `xfer` then rewrites 128 handler calls and names the 11 handler classes to write natively.

## migrate scoring (0-100)
mapdb candidates score conf x 100 (see the mapdb section).
100 unique same-signature rename in the class hierarchy | 98/92 learned from your own ported files | 99 same override name, params changed
(shows new signature) | 85 static helper became an instance method of its first parameter's class | 55-65 similar name / similar
signature | 45 Codec on a related type. Score < 80 = suggestion only. Not solvable by it: paradigm changes (NBT -> ValueInput/Output,
ItemStackHandler -> transfer API, Flywheel/Catnip) and behaviour changes; it lists the break and the nearest candidates.
Typical: `learn` once, then `migrate path/Class.java --out /tmp/draft`, hand-fix REVIEW + low-score items, `sig` the result.

## Known limits / gotchas
- Asset scan finds registrations by `DeferredRegister` variable + `.register*("name"`; Registrate/other systems or
  registrations in loops are invisible (LANG_UNREGISTERED false positives, missing blocks not checked), except
  loops over `DyeColor` that build the id from `colour.getSerializedName()` (Create's DyedBlockList; block items from the
  same map count too).
- `assets` checks only the project namespace; vanilla/other-mod ids and textures are assumed to exist.
- Item definition files (`assets/<ns>/items/`) are required only if that dir exists (1.21.4+ layout).
- The index of Minecraft+NeoForge (~11k types) takes ~10 s the first time, <1 s cached.
- Decompiled MC sources must be unpatched vanilla; NeoForge additions are covered by `neo_patches` + extension heuristics.
- Always still compile/run once in game: rendering, behaviour and data semantics are not verified.

## Porting loop (cheapest in tokens)

1. `modkit port <Create class paths, no .java>` - per class: migrate (renames, class moves, **learned rewrites**) ->
   xform -> `tools/port_imports.py` -> draft written at its package path in the project (`--into DIR`; an existing
   project file is kept and the draft goes to a temp dir unless `--force`), then ONE list of the lines still needing
   hands, judged on the final draft (fixed findings are dropped).
2. Fix only those lines with small edits. Don't re-read or rewrite whole files.
3. `modkit check`; repeat 2-3. Look things up in batches: `modkit api ServerPlayer.openMenu Inventory.save BucketItem.getContent`.

## Learning from finished ports

`learn` harvests from file pairs (same package path in old and new):
- renames (one identifier changed), class moves (changed imports with the same simple name),
- **call rewrites** `.getInt(k) -> .getIntOr(k, 0)`: kept only if the new call reuses every old argument, the rewrite
  covers >= 40% of that call's uses in the old code (drops `Map.get` vs `Registry.get`) and calls no mod-local helper,
- **override changes** `saveAdditional(CompoundTag,Provider) -> (ValueOutput output)`, shown under OVERRIDE findings.

`learn` alone = this project's port (ref vs project) -> `modkit_learned.json`. `learn --pair OLD NEW [--pair ..]`
= other mods' finished 1.21.1 -> 26.x ports (whole checkouts; `src/*/java` paired by source set), filtered to
Minecraft / NeoForge names, merged into the shipped `tools/modkit/learned_ports.json` (`--replace` rebuilds).
`migrate` / `port` read both. Shipped sources: NeoVitae, Thaumaturge, Sophisticated Storage, Sophisticated Backpacks, Mekanism, Applied
Energistics 2 (all 1.21.1 -> 26.1.2; 7173 file pairs). They mostly help with vanilla / NeoForge API (NBT -> ValueIO,
GUI, transfer, overrides); Create-specific conventions are the rules, portfix and render_port. Add any well-ported mod the same way; more pairs = more `learned xN` hits.
Auto-applied by `migrate --out` / `port`: unique same-signature renames, learned renames x>=2, class moves, learned
rewrites with >= 5 uses, >= 85% dominance and no local variable in the template. Everything else is listed.

## Notes

- `api --grep` is a regex on member names (`foo(` is accepted); `Type.member` arguments do exact, inherited
  lookups for many members in one call.
- `migrate` scores < 70 are usually wrong guesses by name similarity; prefer `learned`, REWRITE and REVIEW lines.


## texcheck (texture references)

`python3 tools/texcheck.py [--src DIR] [--assets DIR] [--ns create]`: reports `CTSpriteShifter.getCT` / `SpriteShifter.get`
texture names that have no file under `textures/` (missing texture in game). Standalone, works in other Create addons;
`modkit check` runs it. Unresolvable names (loop variables, config) are skipped and counted, never guessed.
