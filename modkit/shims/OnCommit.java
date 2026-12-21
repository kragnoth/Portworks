package __PACKAGE__;

import java.util.ArrayList;
import java.util.List;

import net.neoforged.neoforge.transfer.transaction.SnapshotJournal;
import net.neoforged.neoforge.transfer.transaction.TransactionContext;

/**
 * Work a virtual handler (the offering slot, the network's fluid views, the radio battery) does only once the
 * outermost transaction commits: queued per transaction, dropped if it aborts. Also keeps a running total of what
 * the open transaction has already claimed, so two moves in one transaction don't both count on the same room.
 */
public final class OnCommit extends SnapshotJournal<OnCommit.State> {
    record State(int actions, long claimed) {
    }

    private final List<Runnable> actions = new ArrayList<>();
    private long claimed;

    /** What the open transaction has already promised (0 outside one). */
    public long claimed() {
        return claimed;
    }

    public void add(TransactionContext tx, long amount, Runnable action) {
        updateSnapshots(tx);
        actions.add(action);
        claimed += amount;
    }

    @Override
    protected State createSnapshot() {
        return new State(actions.size(), claimed);
    }

    @Override
    protected void revertToSnapshot(State snapshot) {
        while (actions.size() > snapshot.actions()) {
            actions.remove(actions.size() - 1);
        }
        claimed = snapshot.claimed();
    }

    @Override
    protected void onRootCommit(State originalState) {
        List<Runnable> run = List.copyOf(actions);
        actions.clear();
        claimed = 0;
        run.forEach(Runnable::run);
    }
}
