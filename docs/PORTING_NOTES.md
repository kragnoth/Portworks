# Porting notes: Create 1.21.1 -> Minecraft 26.1.2 / NeoForge 26.1.2.130

The LLM cheat sheet. Each line was learned the hard way in this port. Verify a signature before using it:
`python3 tools/modkit/modkit.py api <Type> --grep <member>` prints the real members in one call.
Mechanical renames are automated: `modkit xform <CreateFile.java> --out /tmp/x` (rules: built-in + `modkit_rules.json`).

## Names and data

| 1.21.1 | 26.1.2 |
|---|---|
| `ResourceLocation` | `Identifier` |
| `DirectionProperty` | `EnumProperty<Direction>` (`BlockStateProperties.FACING` etc. are `EnumProperty`) |
| `CompoundTag write/read(tag, provider, clientPacket)` | `write(ValueOutput, boolean)` / `read(ValueInput, boolean)`: `putInt`, `getIntOr(k, d)`, `getFloatOr`, `getBooleanOr`, `getString` (Optional), `store(k, codec, v)` / `read(k, codec)` (Optional), `child`, `childOrEmpty`, `childrenList`, `addChild` |
| `ItemStack` save | `output.store("Item", ItemStack.OPTIONAL_CODEC, stack)` |
| `MobEffects.MOVEMENT_SLOWDOWN` | `SLOWNESS`; `fallDistance` is a double |
| `Direction.getNormal()` | `getUnitVec3i()`; `Direction.fromAxisAndDirection(axis, dir)` |
| `level.isClientSide` (field) | `isClientSide()` |
| `player.displayClientMessage(c, true)` | `player.sendOverlayMessage(c)` |
| `level.dimensionType().ultraWarm()` | `level.environmentAttributes().getValue(EnvironmentAttributes.WATER_EVAPORATES, pos)` |
| `new ItemParticleOption(ITEM, stack)` | `new ItemParticleOption(ITEM, ItemStackTemplate.fromNonEmptyStack(stack))`; crafting remainders are `ItemStackTemplate`s |
| `FluidType.getSound(SoundAction)` | `getSound(FluidStack, SoundAction)` |
| Recipe JSON `{"item": "x"}` / `{"tag": "t"}` | `"x"` / `"#t"`; port fluid ingredient `{"ingredient": "minecraft:water", "amount": 250}`, fluid result `{"id": ..., "amount": ...}` |
| Item models only | 1.21.4+ layout: `assets/<ns>/items/<id>.json` item definitions are required too |
| Vanilla now has `minecraft:copper_nugget` | Create's `create:copper_nugget` does not exist in the port |

## Blocks

- `useItemOn(stack, state, level, pos, player, hand, hit)` returns `InteractionResult`; `TRY_WITH_EMPTY_HAND`
  passes on to `useWithoutItem(state, level, pos, player, hit)`, then to the item's `useOn`.
- `neighborChanged(state, level, pos, Block, @Nullable Orientation, boolean)` has **no neighbour position**. Logic that
  needs "which neighbour changed" goes in `updateShape(state, LevelReader, ScheduledTickAccess, pos, dir,
  neighbourPos, neighbourState, RandomSource)` (waterlogging: `ticks.scheduleTick(pos, Fluids.WATER, ...)`,
  helper `foundation/block/ProperWaterloggedBlock`).
- Removal: `onRemove` is gone. `LevelChunk.setBlockState` sets the new state, then calls
  `BlockEntity.preRemoveSideEffects(pos, oldState)` (server, BE still present, `level.getBlockState(pos)` is already
  the new state), then removes the BE, then `Block.affectNeighborsAfterRemoval(state, ServerLevel, pos, moved)`.
  Drops / network updates / multiblock splits go in the BE's `preRemoveSideEffects`. `SmartBlockEntity` calls
  `destroy()` from there.
- Keeping a block entity across a block swap (funnel <-> belt funnel): override
  `shouldChangedStateKeepBlockEntity(oldState)` on the new block, and register the BE type for both blocks.
- `onPlace` runs before the BE exists, but `level.getBlockEntity(pos)` creates it lazily.
- `entityInside(state, level, pos, entity, InsideBlockEffectApplier, boolean)`;
  `getCloneItemStack(LevelReader, pos, state, boolean includeData)` (NeoForge's `IBlockExtension` overload adds `, Player`; xform rule `clone_item`); `updateEntityMovementAfterFallOn(BlockGetter, Entity)`.
- `RenderShape` is only `MODEL` / `INVISIBLE`. `Block.codec()` is optional (concrete).
- `LevelReader` extends `BlockAndLightGetter`, not `BlockAndTintGetter`: helpers that take a level in `updateShape`
  should take `BlockGetter` / `LevelReader`.
- Tick checks: `level.getBlockTicks().hasScheduledTick(pos, block)` (`willTickThisTick` is gone).
- Block events for cheap client effects: `level.blockEvent(pos, block, id, param)` -> `Block.triggerEvent` ->
  `BlockEntity.triggerEvent(id, param)` on server and nearby clients (used for funnel flaps instead of a packet).
- **SmartBlockEntities tick on both sides** (the port's `IBE` ticker = Create's `SmartBlockEntityTicker`, since
  `fix/ibe-client-tick`). Don't override `getTicker` to add a client tick. In `tick()` / `lazyTick()` /
  `initialize()`, guard server-only work (inventory changes, recipes, `sendData` / `notifyUpdate` / `setChanged`,
  item drops, `addFreshEntity`, sounds sent from the server) with `level.isClientSide()`, as Create does.
  Create's `isVirtual()` (ponder) checks fall away: `level.isClientSide && !isVirtual()` is `level.isClientSide()`.
  `modkit check` (wiring) warns on a `getTicker` override that re-adds a tick (`TICKER_OVERRIDE`). A `getTicker`
  override that returns `null` for some states and otherwise `IBE.super.getTicker` is fine (blaze burner).
- **Shape maps are axis-keyed**: the port's `AllShapes.*_VOXEL_POLE` / `*_GEAR` are `Map<Axis, VoxelShape>`, Create's
  are `VoxelShaper`s. `Create: FOUR_VOXEL_POLE.get(Direction.UP)` still compiles (`Map.get(Object)`) but returns
  `null`, and a null shape crashes block-state init at load (C4 rope). Pass `Direction.Axis.Y` / `state.getValue(AXIS)`.
  xform rules `axismap_*` rewrite it; `modkit traps` (part of `check`) flags any left over.
- Sounds: `AllSoundEvents` entries are `DeferredHolder`s, no `playOnServer`: `level.playSound(null, pos, X.get(),
  SoundSource.BLOCKS, vol, pitch)` (xform `playonserver_*`).
- `IBE` has Create's `withBlockEntityDo` / `onBlockEntityUse` / `getBlockEntityOptional` helpers.
- The port's wrench acts in `onItemUseFirst` (before `useItemOn`): wrench logic goes in `IWrenchable.onWrenched`.

## Items and fluids: NeoForge transfer API (no IItemHandler / IFluidHandler)

- `ResourceHandler<ItemResource | FluidResource>`: `size`, `getResource(i)`, `getAmountAsInt/Long(i)`,
  `getCapacityAsLong(i, res)`, `isValid`, `insert(i, res, amount, tx)`, `extract(i, res, amount, tx)` (+ index-free
  defaults). `insert`/`extract` throw on an empty resource.
- Base classes: `ItemStacksResourceHandler`, `FluidStacksResourceHandler` (`stacks`, `capacity` protected; `set()`
  fires `onContentsChanged`, `deserialize` does not). Custom handlers: implement `ResourceHandler` and journal
  state with a `SnapshotJournal` (`createSnapshot` / `revertToSnapshot` / `onRootCommit`, which runs after the root
  transaction closed: safe to sync / change the world there). Examples: `ChuteItemHandler`, `OpenEndedPipe`.
- Transactions: `try (Transaction tx = Transaction.open(null)) { ...; tx.commit(); }` (`openRoot()` too).
  Simulate = don't commit.
- Capabilities: `Capabilities.Item.BLOCK`, `Capabilities.Fluid.BLOCK` / `ITEM`
  (`BlockCapability<ResourceHandler<..>, @Nullable Direction>`); on the server cache lookups with
  `BlockCapabilityCache.create(cap, serverLevel, pos, side)` (auto-invalidates). Register with
  `RegisterCapabilitiesEvent.registerBlockEntity` (see `FluidTankBlockEntity.registerCapabilities`).
- Helpers: `ResourceHandlerUtil.insertStacking`, `ItemUtil.insertItemReturnRemaining`,
  `FluidUtil.interactWithFluidHandler`; port helpers `foundation/item/ItemHelper` (`extract` with
  `ExtractionCountMode`, `insertItemStacked`, `fromItemEntity`), `foundation/fluid/SmartFluidTank`, `FluidHelper`,
  `foundation/blockEntity/behaviour/inventory/InvManipulationBehaviour`.
- Porting slot-by-slot code from `IItemHandler` (Tarbound, M1 in Slagworks): `modkit xfer` retypes it and rewrites
  the calls into the `Slots` shim (one nested transaction per call). Handlers over things that aren't slots (a pool, a
  battery field, a slot that feeds a machine) must not change anything until the outer transaction commits: journal
  the pending change and apply it in `onRootCommit` (`OnCommit` / `Virtual` shims; AE2's 26.1 branch does the same
  with `InternalInventoryResourceHandler extends SnapshotJournal`). Menus: `ResourceHandlerSlot(handler, handler::set, i, x, y)`.

## Players and entities

- `GameProfile` (authlib) is a final record (`id()`, `name()`): build it, don't subclass. NeoForge `FakePlayer(ServerLevel, GameProfile)`.
- `LivingEntity.eat` is gone (food = `DataComponents.FOOD` + consumable); `Item.use` returns `InteractionResult`
  (new stack: `Success.heldItemTransformedTo()`, else the hand item); `Entity.interact(player, hand, Vec3 location)`.
- Inventory save: `inventory.save(output.list(k, ItemStackWithSlot.CODEC))` / `load(input.listOrEmpty(...))`;
  UUIDs `store(k, UUIDUtil.CODEC, id)`.
- No mixins: drops a block pops during an interaction can be caught with an `EntityJoinLevelEvent` listener keyed
  by block position (`DeployerHandler`). Limit an item's own raycast with a transient `BLOCK_INTERACTION_RANGE`
  modifier instead of a wrapped level.
- `IEntityExtension.captureDrops` still exists (`modkit api Entity --inherited` doesn't list it: grep the NeoForge
  extension when a member seems missing).

## Client timing

- **Register client things at mod construction, not in `FMLClientSetupEvent`.** NeoForge 26.1 loads client configs
  right after construction and gathers picture-in-picture GUI renderers (`RegisterPictureInPictureRenderersEvent`) when
  the game renderer is built, both before client setup. Ponder 1.0.52+mc26.1.2 registers both in client setup: its
  config never loads (any scene crashes: "Config value 'editingMode' accessed too early") and its scene renderer is
  never used (scenes open blank). Catnip 1.0.52's config loader also can't fill an empty config (`ConfigValue.set`
  first asserts a value). Workarounds: Slagworks `tarbound/compat/ponder/PonderCompat`, creating-minamalism
  `infrastructure/ponder/PonderClientConfigFix`; remove them when Ponder fixes it.
- `FMLLoadCompleteEvent` still runs before data components are bound: no `new ItemStack(..)` there (Ponder tag
  `.item(...)` icons crash; use `.icon(texture)`).

- **Recipes are parsed before item / fluid components are bound** on the first data load of a game session (a cold
  start; always on a dedicated server). Decoding a real `ItemStack` / `FluidStack` in a recipe codec fails there
  ("... does not have components yet") but works on a later reload, so it hides in testing. Recipe results use
  `ItemStackTemplate` / NeoForge's `FluidStackTemplate` and make stacks on first use (`ProcessingRecipe.getFluidResults`).

- After a cold game start the client can get an entity **before** the block entities of its chunk: a client-side
  `level.getBlockEntity(pos)` may be `null` for a few ticks. Client code must never remove or reset something because a
  block entity is missing; only the server decides (contraptions vanished after a restart because the client discarded
  a controlled contraption whose controller hadn't arrived; `ControlledContraptionEntity.tickContraption`).

## Rendering

- BERs are extract -> render state -> submit: `BlockEntityRenderer<BE, State>` with `createRenderState`,
  `extractRenderState(be, state, partialTicks, cameraPos, crumbling)`, `submit(state, PoseStack,
  SubmitNodeCollector, CameraRenderState)` (`net.minecraft.client.renderer.state.level.CameraRenderState`).
  Culling: `getRenderBoundingBox(BE)`; `shouldRenderOffScreen()` (no args); `getViewDistance()`.
  Light for a part drawn away from the BE (rope segments, belt items): `LevelRenderer.getLightCoords(level, pos)`
  in `extractRenderState` (was `getLightColor`; template). Keep per-part light in the render state, `submit` has no level.
- Kinetic parts: `KineticBlockEntityRenderer.submitPart / submitPartial`; partials authored facing SOUTH.
  Partials: `AllPartialModels.block(path)` + `CachedBuffers.partial(partial, state).light(l).submit(ms, collector)`.
- Items: `ItemModelResolver.updateForTopItem(renderState, stack, ItemDisplayContext, level, null, 0)` then
  `ItemStackRenderState.submit(ms, collector, light, OverlayTexture.NO_OVERLAY, 0)`.
- Fluids: port `FluidRenderer.renderFluidBox(...)` / `renderFluidStream(...)`.
- `BakedQuad` is a record; block model geometry is lit by the shader from normals (no CPU diffuse).
- World-position-dependent block models (connected / tiled textures): a NeoForge `DelegateBlockStateModel` that
  overrides `collectParts(BlockAndTintGetter, BlockPos, BlockState, RandomSource, List<BlockStateModelPart>)`, wraps
  each part and rebuilds quads (`new BakedQuad(..., packedUV0..3, direction, materialInfo, bakedNormals,
  bakedColors)`, UVs via `UVPair.pack / unpackU / unpackV`). Install in `ModelEvent.ModifyBakingResult`
  (`getBakingResult().blockStateModels()`). No geometry key (the default) = never cached, required when the model
  reads neighbours. Examples: `TiledBlockStateModel`, `CTBlockStateModel` (+ `FluidTankModel`, table in
  `AllCTBehaviours`). Occluded faces: NeoForge `Block.shouldRenderFace(level, pos, state, neighbour, face)`.
  Neighbour appearance: `BlockState.getAppearance(level, pos, face, queryState, queryPos)`.
- Block atlas: every `assets/<ns>/textures/block/**` texture is in it (vanilla `blocks` atlas = `directory` source
  `block`), so extra sheets (`_connected`, `_scroll`) need no atlas JSON.
- Model JSON `"render_type": "minecraft:cutout"` for see-through models (funnels, chutes, windows).

## Mod compat seen in M1 (Tarbound)

- Jade (1.21.6+): a data provider (`IServerDataProvider`) may not also be the component provider; split them with the
  same uid (Jade's own `FurnaceProvider` + `FurnaceProvider.Client`). `jade_split_26_1` does it.
- World overlays that show through walls: a copy of vanilla's line pipeline with
  `DepthStencilState(CompareOp.ALWAYS_PASS, false)`, registered in `RegisterRenderPipelinesEvent`, drawn from
  `SubmitCustomGeometryEvent` with `ShapeRenderer.renderShape` (`tarbound/client/LinesThroughWalls`).
- See-through items: there is no buffer source to wrap any more; wrap the `SubmitNodeCollector` and resubmit
  `submitItem` quads on `Sheets.translucentItemSheet()` / `translucentBlockItemSheet()` with scaled alpha
  (`tarbound/client/FadedItems`).
- Resource paths that changed: vanilla textures moved into folders (`entity/enchanting_table_book` ->
  `entity/enchantment/...`; table in `tools/modkit/convert/texmoves.json`), `global_loot_modifiers.json` is gone
  (every file in `loot_modifiers/` loads), the `neoforge:fluid_container` model loader is gone. `resfix` handles all three.

## Recipes and JEI

- Client recipe access: sync the type in `Create.onDatapackSync` (`event.sendRecipes(...)`), look up with
  `CreateRecipeAccess.byType(level, type)` (not `level.getRecipeManager()` on the client).
- Every new recipe type gets a JEI category in `compat/jei/CreateJEI.java` (`ProcessingCategory` covers item +
  fluid slots and heat).

## Not available: write around it

Flywheel visuals (allowed since 6.12.0, but the block entity renderer comes first: it is the fallback when Flywheel's
backend is off), Catnip / Ponder (dependencies since 6.12.0; `foundation/lib` replacements win where they exist, see `docs/catnip-replacements.md`;
`tools/port_imports.py FILE` rewrites the imports, onto Catnip 26.1.2's `api` / `api.client` packages for the rest), Registrate (plain
`DeferredRegister`, JSON by hand or `modkit port-assets`), advancements, connected textures (not ported yet).

Mixins: the port has none (no mixin config). Create's accessor mixins are replaced in plain Java where the value is
public another way (C0: `StateHolderAccessor.getOwner()` -> `BlockState.getBlock()` / `FluidState.getType()` in
`SimpleRegistryImpl`). When a field really is private, add an access transformer (`META-INF/accesstransformer.cfg`)
instead of a mixin.

## useWithoutItem runs with an item in hand

When `useItemOn` returns `TRY_WITH_EMPTY_HAND`, vanilla calls `useWithoutItem` for the main hand **whatever it
holds**. Logic Create guarded with `stack.isEmpty()` inside `useItemOn` (belt / millstone / chute: "take the items")
must keep that guard when it moves to `useWithoutItem`: `if (!player.getMainHandItem().isEmpty()) return PASS;`.
Without it the block swallows every right-click and nothing can be placed against it (found on the belt, 2026-12-20).

