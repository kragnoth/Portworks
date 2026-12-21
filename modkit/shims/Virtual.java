package __PACKAGE__;

import java.util.function.IntSupplier;
import java.util.function.LongSupplier;
import java.util.function.Predicate;

import net.neoforged.neoforge.fluids.FluidStack;
import net.neoforged.neoforge.transfer.ResourceHandler;
import net.neoforged.neoforge.transfer.energy.EnergyHandler;
import net.neoforged.neoforge.transfer.fluid.FluidResource;
import net.neoforged.neoforge.transfer.transaction.TransactionContext;

/**
 * Transfer-API handlers over stores that aren't slot inventories (the radio's battery, the pool's fluids and
 * energy). Each is given "how much would move" and "move it" as one function with a simulate flag: inside a
 * transaction it only asks (counting what the transaction already claimed), and the real move runs when the
 * outermost transaction commits ({@link OnCommit}).
 */
public final class Virtual {
    private Virtual() {
    }

    /** {@code move.apply(amount, simulate)} -> how much moved. */
    @FunctionalInterface
    public interface Move {
        int apply(int amount, boolean simulate);
    }

    /** {@code move.apply(fluid, amount, simulate)} -> how much moved. */
    @FunctionalInterface
    public interface FluidMove {
        int apply(FluidStack fluid, int amount, boolean simulate);
    }

    private static int claim(OnCommit journal, TransactionContext tx, int amount, Move move) {
        if (amount <= 0) {
            return 0;
        }
        int pending = (int) journal.claimed();
        int can = move.apply(pending + amount, true) - pending;
        if (can <= 0) {
            return 0;
        }
        journal.add(tx, can, () -> move.apply(can, false));
        return can;
    }

    public static EnergyHandler energy(IntSupplier stored, IntSupplier capacity, Move receive, Move extract) {
        OnCommit in = new OnCommit();
        OnCommit out = new OnCommit();
        return new EnergyHandler() {
            @Override
            public long getAmountAsLong() {
                return stored.getAsInt();
            }

            @Override
            public long getCapacityAsLong() {
                return capacity.getAsInt();
            }

            @Override
            public int insert(int amount, TransactionContext tx) {
                return claim(in, tx, amount, receive);
            }

            @Override
            public int extract(int amount, TransactionContext tx) {
                return claim(out, tx, amount, extract);
            }
        };
    }

    /**
     * One tank. {@code shown} is what it reports holding (EMPTY for a sink), {@code accepts} which fluids it takes or
     * gives, {@code fill} / {@code drain} move them (null: that way is closed).
     */
    public static ResourceHandler<FluidResource> tank(java.util.function.Supplier<FluidStack> shown, LongSupplier capacity,
            Predicate<FluidResource> accepts, FluidMove fill, FluidMove drain) {
        OnCommit in = new OnCommit();
        OnCommit out = new OnCommit();
        return new ResourceHandler<FluidResource>() {
            @Override
            public int size() {
                return 1;
            }

            @Override
            public FluidResource getResource(int index) {
                FluidStack s = shown.get();
                return s.isEmpty() ? FluidResource.EMPTY : FluidResource.of(s);
            }

            @Override
            public long getAmountAsLong(int index) {
                return shown.get().getAmount();
            }

            @Override
            public long getCapacityAsLong(int index, FluidResource resource) {
                return capacity.getAsLong();
            }

            @Override
            public boolean isValid(int index, FluidResource resource) {
                return !resource.isEmpty() && accepts.test(resource);
            }

            @Override
            public int insert(int index, FluidResource resource, int amount, TransactionContext tx) {
                if (fill == null || resource.isEmpty() || !accepts.test(resource)) {
                    return 0;
                }
                FluidStack proto = resource.toStack(1);
                return claim(in, tx, amount, (n, sim) -> fill.apply(proto, n, sim));
            }

            @Override
            public int extract(int index, FluidResource resource, int amount, TransactionContext tx) {
                if (drain == null || resource.isEmpty() || !accepts.test(resource)) {
                    return 0;
                }
                FluidStack proto = resource.toStack(1);
                return claim(out, tx, amount, (n, sim) -> drain.apply(proto, n, sim));
            }
        };
    }
}
