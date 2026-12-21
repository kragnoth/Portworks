# Shims: drop-in helpers for 26.1.2 redesigns

Copy into the mod and set the package:
`sed 's/__PACKAGE__/com.example.mymod.compat/' tools/modkit/shims/ItemKinds.java > src/main/java/com/example/mymod/compat/ItemKinds.java`

| Shim | Replaces (1.21.1) | How |
|---|---|---|
| `ItemKinds.java` | `instanceof ArmorItem / TieredItem / DiggerItem / SwordItem`, `Tiers`, `ArmorItem.getType()/getMaterial()`, `Equipable` | data components: `equippable` slot + armour stats, tool tags (spears too) / `tool` + `weapon` + `repairable`, repair tag -> vanilla `ToolMaterial`, equipment asset id = armour material |

Used by Hallmarked and Workbench Wisdom. Item-based checks become stack-based (`ItemKinds.isArmor(stack)`; for an
`Item` use `item.getDefaultInstance()`).

| `Slots.java` | `IItemHandler` / `IFluidHandler` / `IEnergyStorage` calls (`getStackInSlot`, `insertItem(slot, stack, simulate)`, `fill(stack, action)`, `receiveEnergy` ...) | static helpers over `ResourceHandler` / `EnergyHandler`, one nested `Transaction` per call, committed unless simulating; `set(ItemStacksResourceHandler, slot, stack)`. `modkit xfer` rewrites calls into it |
| `OnCommit.java` | handlers whose change must not happen until the action is final (a slot that feeds a machine, a battery backed by a field) | `SnapshotJournal` that queues Runnables per transaction and runs them when the root transaction commits; `claimed()` for amounts already promised |
| `Virtual.java` | handlers over values that aren't slots (a pool, a counter) | `Virtual.energy(stored, capacity, receive, extract)` / `Virtual.tank(shown, capacity, accepts, fill, drain)`, built on OnCommit |

Slots / OnCommit / Virtual came from the Tarbound port into Slagworks (M1); OnCommit / Virtual follow the pattern of
AE2's 26.1 branch (`InternalInventoryResourceHandler extends SnapshotJournal`). Copy OnCommit with Virtual.

