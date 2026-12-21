package __PACKAGE__;

import net.minecraft.world.item.ItemStack;
import net.neoforged.neoforge.fluids.FluidStack;
import net.neoforged.neoforge.transfer.ResourceHandler;
import net.neoforged.neoforge.transfer.energy.EnergyHandler;
import net.neoforged.neoforge.transfer.fluid.FluidResource;
import net.neoforged.neoforge.transfer.fluid.FluidUtil;
import net.neoforged.neoforge.transfer.item.ItemResource;
import net.neoforged.neoforge.transfer.item.ItemUtil;
import net.neoforged.neoforge.transfer.transaction.Transaction;

/**
 * Single-operation helpers over the transfer API, for slot-by-slot storage logic ported from IItemHandler / IFluidHandler / IEnergyStorage: each call runs in its own
 * transaction (nested in the caller's, if one is open) and commits only when {@code simulate} is false.
 */
@SuppressWarnings("deprecation")
public final class Slots {
    private Slots() {
    }

    public static Transaction open() {
        return Transaction.open(Transaction.getCurrentOpenedTransaction());
    }

    @SuppressWarnings("unchecked")
    public static ResourceHandler<ItemResource>[] arrayItemResource(int n) {
        return (ResourceHandler<ItemResource>[]) new ResourceHandler[n];
    }

    // ---- items

    public static int slots(ResourceHandler<ItemResource> h) {
        return h.size();
    }

    public static ItemStack stack(ResourceHandler<ItemResource> h, int slot) {
        return ItemUtil.getStack(h, slot);
    }

    /** @return what didn't fit */
    public static ItemStack insert(ResourceHandler<ItemResource> h, int slot, ItemStack stack, boolean simulate) {
        if (stack.isEmpty()) {
            return ItemStack.EMPTY;
        }
        try (Transaction tx = open()) {
            int in = h.insert(slot, ItemResource.of(stack), stack.getCount(), tx);
            if (!simulate) {
                tx.commit();
            }
            return in >= stack.getCount() ? ItemStack.EMPTY : stack.copyWithCount(stack.getCount() - in);
        }
    }

    /** @return what came out */
    public static ItemStack extract(ResourceHandler<ItemResource> h, int slot, int amount, boolean simulate) {
        ItemResource res = h.getResource(slot);
        if (res.isEmpty() || amount <= 0) {
            return ItemStack.EMPTY;
        }
        try (Transaction tx = open()) {
            int out = h.extract(slot, res, amount, tx);
            if (!simulate) {
                tx.commit();
            }
            return out <= 0 ? ItemStack.EMPTY : res.toStack(out);
        }
    }

    /** Puts a stack straight into a slot (menus, drops): no validity or capacity checks. */
    public static void set(net.neoforged.neoforge.transfer.item.ItemStacksResourceHandler h, int slot, ItemStack stack) {
        h.set(slot, stack.isEmpty() ? ItemResource.EMPTY : ItemResource.of(stack), stack.getCount());
    }

    public static int limit(ResourceHandler<ItemResource> h, int slot) {
        return (int) Math.min(Integer.MAX_VALUE, h.getCapacityAsLong(slot, h.getResource(slot)));
    }

    public static boolean valid(ResourceHandler<ItemResource> h, int slot, ItemStack stack) {
        return !stack.isEmpty() && h.isValid(slot, ItemResource.of(stack));
    }

    // ---- fluids

    public static int tanks(ResourceHandler<FluidResource> h) {
        return h.size();
    }

    public static FluidStack fluid(ResourceHandler<FluidResource> h, int tank) {
        return FluidUtil.getStack(h, tank);
    }

    public static int capacity(ResourceHandler<FluidResource> h, int tank) {
        return (int) Math.min(Integer.MAX_VALUE, h.getCapacityAsLong(tank, h.getResource(tank)));
    }

    public static boolean valid(ResourceHandler<FluidResource> h, int tank, FluidStack stack) {
        return !stack.isEmpty() && h.isValid(tank, FluidResource.of(stack));
    }

    /** @return how much went in */
    public static int fill(ResourceHandler<FluidResource> h, FluidStack stack, boolean simulate) {
        if (stack.isEmpty()) {
            return 0;
        }
        try (Transaction tx = open()) {
            int in = h.insert(FluidResource.of(stack), stack.getAmount(), tx);
            if (!simulate) {
                tx.commit();
            }
            return in;
        }
    }

    /** @return what came out (only fluid matching {@code stack}) */
    public static FluidStack drain(ResourceHandler<FluidResource> h, FluidStack stack, boolean simulate) {
        if (stack.isEmpty()) {
            return FluidStack.EMPTY;
        }
        FluidResource res = FluidResource.of(stack);
        try (Transaction tx = open()) {
            int out = h.extract(res, stack.getAmount(), tx);
            if (!simulate) {
                tx.commit();
            }
            return out <= 0 ? FluidStack.EMPTY : res.toStack(out);
        }
    }

    /** @return up to {@code amount} of the first fluid that comes out */
    public static FluidStack drain(ResourceHandler<FluidResource> h, int amount, boolean simulate) {
        for (int i = 0; i < h.size() && amount > 0; i++) {
            FluidResource res = h.getResource(i);
            if (res.isEmpty()) {
                continue;
            }
            try (Transaction tx = open()) {
                int out = h.extract(res, amount, tx);
                if (out > 0) {
                    if (!simulate) {
                        tx.commit();
                    }
                    return res.toStack(out);
                }
            }
        }
        return FluidStack.EMPTY;
    }

    // ---- energy

    public static int stored(EnergyHandler h) {
        return h.getAmountAsInt();
    }

    public static int maxStored(EnergyHandler h) {
        return h.getCapacityAsInt();
    }

    public static int receive(EnergyHandler h, int amount, boolean simulate) {
        if (amount <= 0) {
            return 0;
        }
        try (Transaction tx = open()) {
            int in = h.insert(amount, tx);
            if (!simulate) {
                tx.commit();
            }
            return in;
        }
    }

    public static int extract(EnergyHandler h, int amount, boolean simulate) {
        if (amount <= 0) {
            return 0;
        }
        try (Transaction tx = open()) {
            int out = h.extract(amount, tx);
            if (!simulate) {
                tx.commit();
            }
            return out;
        }
    }

    public static boolean canReceive(EnergyHandler h) {
        return receive(h, 1, true) > 0 || h.getAmountAsLong() >= h.getCapacityAsLong() && h.getCapacityAsLong() > 0;
    }

    public static boolean canExtract(EnergyHandler h) {
        return extract(h, 1, true) > 0;
    }
}
