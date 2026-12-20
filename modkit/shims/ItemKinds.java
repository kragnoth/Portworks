package __PACKAGE__;

import java.util.List;
import java.util.Locale;
import java.util.Optional;

import org.jspecify.annotations.Nullable;

import net.minecraft.core.component.DataComponents;
import net.minecraft.resources.Identifier;
import net.minecraft.tags.ItemTags;
import net.minecraft.tags.TagKey;
import net.minecraft.world.entity.EquipmentSlot;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.ToolMaterial;
import net.minecraft.world.item.component.ItemAttributeModifiers;
import net.minecraft.world.item.enchantment.Enchantable;
import net.minecraft.world.item.enchantment.Repairable;
import net.minecraft.world.item.equipment.ArmorMaterial;
import net.minecraft.world.item.equipment.ArmorMaterials;
import net.minecraft.world.item.equipment.Equippable;

/**
 * What 1.21.1's TieredItem / Tiers / ArmorItem / Equipable told us, read from 26.1.2's data components.
 * <ul>
 * <li>Tool or weapon: the vanilla tool item tags (26.1 spears included), or a {@code tool} / {@code weapon} component.</li>
 * <li>Vanilla tool tier (old {@code Tiers} name: wood, stone, copper, iron, diamond, gold, netherite): the
 * {@code repairable} tag equals that {@link ToolMaterial}'s repair tag.</li>
 * <li>Armor: {@code equippable} in a head / chest / legs / feet slot with an armor attribute (elytra, pumpkins and
 * animal armor are not armor, as before). Armor material id = the equipment asset id (minecraft:iron ...), the same
 * ids the old ArmorMaterial registry used.</li>
 * </ul>
 */
public final class ItemKinds {

	private record Named(String name, ToolMaterial material) {}

	private static final List<Named> VANILLA_TOOLS = List.of(new Named("wood", ToolMaterial.WOOD),
		new Named("stone", ToolMaterial.STONE), new Named("copper", ToolMaterial.COPPER),
		new Named("iron", ToolMaterial.IRON), new Named("diamond", ToolMaterial.DIAMOND),
		new Named("gold", ToolMaterial.GOLD), new Named("netherite", ToolMaterial.NETHERITE));

	private static final List<ArmorMaterial> VANILLA_ARMOR = List.of(ArmorMaterials.LEATHER, ArmorMaterials.COPPER,
		ArmorMaterials.CHAINMAIL, ArmorMaterials.IRON, ArmorMaterials.GOLD, ArmorMaterials.DIAMOND,
		ArmorMaterials.TURTLE_SCUTE, ArmorMaterials.NETHERITE);

	private ItemKinds() {}

	/** Old {@code instanceof TieredItem}: swords and digging tools (tags or tool / weapon components). */
	public static boolean isTool(ItemStack stack) {
		return stack.is(ItemTags.SWORDS) || stack.is(ItemTags.SPEARS) || stack.is(ItemTags.AXES)
			|| stack.is(ItemTags.PICKAXES) || stack.is(ItemTags.SHOVELS) || stack.is(ItemTags.HOES)
			|| (stack.has(DataComponents.TOOL) || stack.has(DataComponents.WEAPON)) && stack.has(DataComponents.REPAIRABLE);
	}

	public static boolean isSwordLike(ItemStack stack) {
		return stack.is(ItemTags.SWORDS) || stack.is(ItemTags.SPEARS) || stack.has(DataComponents.WEAPON) && !isDigger(stack);
	}

	/** Old {@code instanceof DiggerItem}. */
	public static boolean isDigger(ItemStack stack) {
		return stack.is(ItemTags.PICKAXES) || stack.is(ItemTags.SHOVELS) || stack.is(ItemTags.HOES)
			|| stack.is(ItemTags.AXES);
	}

	/** Old {@code ((TieredItem) item).getTier()} when it was a vanilla {@code Tiers} constant, lower case. */
	public static @Nullable String vanillaToolTier(ItemStack stack) {
		ToolMaterial m = vanillaToolMaterial(stack);
		if (m == null) return null;
		for (Named n : VANILLA_TOOLS) if (n.material == m) return n.name;
		return null;
	}

	public static @Nullable ToolMaterial vanillaToolMaterial(ItemStack stack) {
		if (!isTool(stack)) return null;
		TagKey<Item> tag = repairTag(stack);
		if (tag == null) return null;
		for (Named n : VANILLA_TOOLS) if (n.material.repairItems().equals(tag)) return n.material;
		return null;
	}

	public static @Nullable TagKey<Item> repairTag(ItemStack stack) {
		Repairable r = stack.get(DataComponents.REPAIRABLE);
		return r == null ? null : r.items().unwrapKey().orElse(null);
	}

	public static int enchantability(ItemStack stack) {
		Enchantable e = stack.get(DataComponents.ENCHANTABLE);
		return e == null ? 0 : e.value();
	}

	/** Head / chest / legs / feet slot of a piece of armor, or null (old {@code instanceof ArmorItem}). */
	public static @Nullable EquipmentSlot armorSlot(ItemStack stack) {
		Equippable eq = stack.get(DataComponents.EQUIPPABLE);
		if (eq == null) return null;
		EquipmentSlot slot = eq.slot();
		if (slot != EquipmentSlot.HEAD && slot != EquipmentSlot.CHEST && slot != EquipmentSlot.LEGS
			&& slot != EquipmentSlot.FEET) return null;
		return armorValue(stack) > 0 ? slot : null;
	}

	public static boolean isArmor(ItemStack stack) {
		return armorSlot(stack) != null;
	}

	/** Equippable slot of anything wearable (old {@code Equipable}), or null. */
	public static @Nullable EquipmentSlot equipSlot(ItemStack stack) {
		Equippable eq = stack.get(DataComponents.EQUIPPABLE);
		return eq == null ? null : eq.slot();
	}

	/** Horse / wolf armor (old AnimalArmorItem): worn in the body slot. */
	public static boolean isAnimalArmor(ItemStack stack) {
		return equipSlot(stack) == EquipmentSlot.BODY;
	}

	/** Old {@code armorItem.getMaterial().unwrapKey().location()}: the equipment asset id. */
	public static Optional<Identifier> armorMaterialId(ItemStack stack) {
		Equippable eq = stack.get(DataComponents.EQUIPPABLE);
		if (eq == null || !isArmor(stack)) return Optional.empty();
		return eq.assetId().map(k -> k.identifier());
	}

	public static @Nullable ArmorMaterial vanillaArmorMaterial(ItemStack stack) {
		Identifier id = armorMaterialId(stack).orElse(null);
		if (id == null) return null;
		for (ArmorMaterial m : VANILLA_ARMOR) if (m.assetId().identifier().equals(id)) return m;
		return null;
	}

	/** Armor points of this piece (sum of its armor attribute modifiers). */
	public static double armorValue(ItemStack stack) {
		ItemAttributeModifiers mods = stack.getOrDefault(DataComponents.ATTRIBUTE_MODIFIERS, ItemAttributeModifiers.EMPTY);
		double total = 0;
		for (ItemAttributeModifiers.Entry e : mods.modifiers())
			if (e.attribute().value() == Attributes.ARMOR.value()) total += e.modifier().amount();
		return total;
	}

	public static String lower(String s) {
		return s.toLowerCase(Locale.ROOT);
	}
}
