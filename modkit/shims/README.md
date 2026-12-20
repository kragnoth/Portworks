# Shims: drop-in helpers for 26.1.2 redesigns

Copy into the mod and set the package:
`sed 's/__PACKAGE__/com.example.mymod.compat/' tools/modkit/shims/ItemKinds.java > src/main/java/com/example/mymod/compat/ItemKinds.java`

| Shim | Replaces (1.21.1) | How |
|---|---|---|
| `ItemKinds.java` | `instanceof ArmorItem / TieredItem / DiggerItem / SwordItem`, `Tiers`, `ArmorItem.getType()/getMaterial()`, `Equipable` | data components: `equippable` slot + armour stats, tool tags (spears too) / `tool` + `weapon` + `repairable`, repair tag -> vanilla `ToolMaterial`, equipment asset id = armour material |

Used by Hallmarked and Workbench Wisdom. Item-based checks become stack-based (`ItemKinds.isArmor(stack)`; for an
`Item` use `item.getDefaultInstance()`).
