# Create addons on creating-minamalism (26.1.2)

creating-minamalism is Create 6.0.11 ported to Minecraft 26.1.2 / NeoForge 26.1.2.130 (mod id `create`, version
6.10.x). Addons build against it from source and run with its jar. This page says what an addon can use, what it
cannot, and how to port one. Worked example: Blightworks, branch `mc26.1.2` of kragnoth/blightworks
(`PORTING_26.1.2.md` there).

## 1. Building against the port

Gradle composite build: no jar to copy, the port compiles from a checkout next to the addon.

```groovy
// settings.gradle
def minamalism = file(providers.gradleProperty('minamalism_dir').getOrElse('../creating-minamalism'))
includeBuild(minamalism) {
    dependencySubstitution { substitute module('com.simibubi.create:create') using project(':') }
}
// build.gradle
dependencies { compileOnly 'com.simibubi.create:create' }
```

mods.toml: depend on `create`, `versionRange = "[6.10.0,)"`. Java 25, moddev 2.0.150, NeoForge 26.1.2.130.

## 2. Porting an addon

```bash
M="python3 tools/modkit/modkit.py"
$M addon-gap /path/to/addon-1.21.1/src/main/java   # what the port lacks, by Create system
# then the general recipe in AGENTS.md: oldcp -> convert -> errcount -> resfix -> finish PORT? lines
python3 tools/port_imports.py /path/to/ported/src/main/java   # Catnip / Flywheel imports -> foundation.lib
```

`addon-gap` prints `MISSING` (in Create, not ported yet: port it into the port first, or switch the feature off in
the addon) and `NEVER` (no counterpart by design, see section 4). Blightworks gave 7 MISSING (contraptions, Extendo
Grip), which is exactly what its 26.1.2 branch switched off.

## 3. Addon API that is there

| Create 6 API | In the port | Notes |
|---|---|---|
| `SimpleRegistry` (+ `Provider.forBlockTag` ...) | `api/registry/SimpleRegistry` | as Create; `get(StateHolder)` takes block and fluid states only |
| `BlockStressValues.IMPACTS` / `CAPACITIES` | same | registered value wins, else the port's stress config; no `RPM` / `setGeneratorSpeed` |
| `TooltipModifier.REGISTRY`, `ItemDescription.Modifier` | same | hold-Shift summaries from `<item key>.tooltip.*` lang keys; register in client setup |
| `BoilerHeater`, `CreateRegistries`, `CreateDataMaps` (blaze burner fuels), goggles interfaces (`IHaveGoggleInformation` ...), `BlockEntityBehaviourEvent`, `PipeCollisionEvent`, `ConnectivityHandler` | same | as Create |
| `BlockSpoutingBehaviour.BY_BLOCK` / `BY_BLOCK_ENTITY`, `StateChangingBehavior`, `CauldronSpoutingBehavior.CAULDRON_INFO` | same | spout fills the block two below (cauldrons, farmland, mud by default) |
| `OpenPipeEffectHandler.REGISTRY` | same | runs on fluid poured from an open pipe end (water, lava, milk by default; no potion / tea fluids yet) |
| `CTModel` (wrapping baked models yourself) | `foundation/model/CTBlockStateModel` | same `(model, behaviour)` constructor; rule `ctmodel` rewrites it. Prefer the `AllCTBehaviours` hooks below |
| `AllSpecialTextures` | same | plain enum (no Catnip `BindableTexture`); the port's Outliner does not draw face textures yet |
| Registrate `connectedTextures(...)` / `casingConnectivity(...)` / `blockModel(...)`, `BuilderTransformers.casing` | `AllCTBehaviours.connectedTextures` / `casingConnectivity` / `blockModel` / `casing` | client only, call from client setup; suppliers are read at every model bake. Sprite shifts: `CTSpriteShifter.getCT`, `SpriteShifter.get` |
| Flywheel `PartialModel.of` | `AllPartialModels.Partial.of(id)`; `DirectionalPartial.of(id)` / `.horizontal(id)` | call before models register (static field initialised from the mod constructor) |
| Kinetics, belts, depot, processing recipes (`ProcessingRecipe`, `StandardProcessingRecipe`), fan processing types, smart block entity behaviours (filtering, scroll values), fluids (pipes, tanks, spout, drain), funnels, chutes, vaults, steam engine / boiler, deployer, mechanical arm, metal girders (`GirderBlock`, `GirderPlacementHelper`, `ConnectedGirderModel` to extend) | in the port | check a class with `addon-gap` or `ls src/main/java/com/simibubi/create/...` |
| `ClientContraption#getRenderLevel()`, `VirtualRenderWorld` | same (`foundation/virtualWorld/VirtualRenderWorld`) | a compat level with the contraption's blocks only (no block entities, no Flywheel `VisualizationLevel`, light from the real level); lets addons compiled against Create (Sophisticated Item Actions) link and read block states / shapes |

Capabilities are NeoForge's transfer API (`ResourceHandler<ItemResource>` / `<FluidResource>`), not
`IItemHandler` / `IFluidHandler`; `ItemHelper` takes `ResourceHandler<ItemResource>`.

## 4. Not there by design (no counterpart)

| Create 6 / library | Use instead |
|---|---|
| Registrate (`CreateRegistrate`, builders, `.onRegister(...)` transformers) | NeoForge `DeferredRegister`; the hooks in section 3 for CT, casing connectivity, block models, tooltips; `BlockStressValues.IMPACTS.register` in common setup |
| Flywheel visuals (`*Visual`, `*Instance`, `AllInstanceTypes`, `VisualizationManager`) and `SafeBlockEntityRenderer` | Create's own visuals aren't ported yet (Flywheel visuals are allowed, on top of a renderer); first a 26.1 `BlockEntityRenderer`: `extractRenderState` copies what it needs into a render state, `submit` draws with `CachedBuffers` / `SuperByteBuffer` (`.light(...)`, `.rotateCentered(...)`, `.submit(poseStack, collector)`). `KineticBlockEntityRenderer` statics: `shaft(axis)`, `getAngleForBe(be, pos, axis, partialTicks)`, `getRenderTime(level, partialTicks)` |
| Catnip | `foundation.lib` where the port has the class (same names; table in `docs/catnip-replacements.md`), else the real Catnip 26.1.2 (a dependency since 6.12.0; packages moved under `api` / `api.client`). `tools/port_imports.py` rewrites both |
| Ponder | the real Ponder 26.1.2 is a dependency (imports under `api.client`; `port_imports.py` maps them). Create's own scenes and `CreatePonderPlugin` aren't ported yet, so an addon's scenes that reuse Create's helpers wait for that |

## 5. Not ported yet (planned)

Contraptions (movement behaviours, `BlockMovementChecks`, actors, mounted storage, trains), Display Link sources /
targets, potion and tea fluids (honey and chocolate are in, `AllFluids`), `KineticStats` (stress / speed lines on kinetic item tooltips), Create's recipe datagen
(`api/data/recipe`), Extendo Grip, schematics. `docs/AGENT_GUIDE.md` section 3 has the current status.
