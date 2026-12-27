import { api } from "../api.js";
import type { ActionContext } from "./context.js";
import { epochs } from "./epochs.js";
import type { Id, Snapshot, Transaction } from "../types.js";
import { mergeTransactions } from "../mergeTransactions.js";
export interface RemovalActions {
    bulkTransactions: (
        action: "hide" | "unhide" | "delete",
        ids: Id[],
        expected: (string | null)[],
    ) => Promise<void>;
    deleteTransaction: (txId: Id) => Promise<boolean>;
}
function removeTransactions(snapshot: Snapshot, hiddenTx: Transaction[] | null, ids: Set<Id>) {
    const removeRelationships = (rows: Transaction[]) =>
        rows
            .filter((t) => !ids.has(t.id))
            .map((transaction) => {
                let updated = transaction;
                if (transaction.refundOfId != null && ids.has(transaction.refundOfId))
                    updated = {
                        ...updated,
                        refundOfId: null,
                        refundPartId: null,
                        categoryId: null,
                    };
                if (transaction.refundIds?.some((id) => ids.has(id)) === true)
                    updated = {
                        ...updated,
                        refundIds: transaction.refundIds.filter((refundId) => !ids.has(refundId)),
                    };
                return updated;
            });
    const transactions = removeRelationships(snapshot.transactions);
    return {
        snapshot: {
            ...snapshot,
            ...(snapshot.demoReconciles && {
                demoReconciles: Object.fromEntries(
                    Object.entries(snapshot.demoReconciles).map(([id, events]) => [
                        id,
                        events.map((event) =>
                            event.adjustmentTxId != null && ids.has(event.adjustmentTxId)
                                ? { ...event, adjustmentTxId: null }
                                : event,
                        ),
                    ]),
                ),
            }),
            transactions,
            transfers: snapshot.transfers.filter((t) => !ids.has(t.outTxId) && !ids.has(t.inTxId)),
            transactionsTotal: Math.max(
                0,
                (snapshot.transactionsTotal ?? snapshot.transactions.length) -
                    snapshot.transactions.length +
                    transactions.length,
            ),
        },
        hiddenTx: hiddenTx == null ? null : removeRelationships(hiddenTx),
    };
}

export function createRemovalActions({
    get,
    set,
    isDemo,
    requireSnapshot,
    sessionStamp,
    assertCurrentSession,
    txPatchChain,
    trackTxMutation,
    restartActiveFill,
}: Pick<
    ActionContext,
    "get" | "set" | "isDemo" | "requireSnapshot" | "sessionStamp" | "assertCurrentSession"
> & {
    txPatchChain: ReadonlyMap<Id, Promise<unknown>>;
    trackTxMutation: <T>(id: Id, next: Promise<T>) => Promise<T>;
    restartActiveFill: () => void;
}): RemovalActions {
    return {
        async bulkTransactions(action, ids, expected) {
            const selected = new Set(ids);
            if (!isDemo()) {
                const stamp = sessionStamp();
                const request = Promise.allSettled(
                    ids.flatMap((id) => txPatchChain.get(id) ?? []),
                ).then(() => {
                    assertCurrentSession(stamp);
                    return api.bulkTransactions(action, ids, expected);
                });
                const [result] = await Promise.all([
                    request,
                    ...ids.map((id) => trackTxMutation(id, request)),
                ]);
                assertCurrentSession(stamp);
                if (result.affected !== selected.size) {
                    const error = await get().load({ preserveView: true });
                    throw new Error(
                        `Updated ${result.affected} of ${selected.size} transactions. ${error ?? "Refresh to check the selection."}`,
                    );
                }
            }
            const snapshot = requireSnapshot(get().snapshot);
            const hiddenTx = get().hiddenTx;
            function partialRestore() {
                if (
                    action === "unhide" &&
                    snapshot.transactions.length <
                        (snapshot.transactionsTotal ?? snapshot.transactions.length)
                ) {
                    return true;
                }
            }

            if (partialRestore() === true) {
                const error = await get().load({ preserveView: true });
                if (error !== null)
                    throw new Error(`Transactions restored, but refresh failed: ${error}`);
                return;
            }
            if (action === "delete") {
                set(removeTransactions(snapshot, hiddenTx, selected));
            } else {
                const hide = action === "hide";
                const visible = snapshot.transactions;
                const hidden = hiddenTx ?? [];
                const source = hide ? visible : hidden;
                const moved = source
                    .filter((t) => selected.has(t.id))
                    .map((t) => ({ ...t, hidden: hide }));
                const remaining = source.filter((t) => !selected.has(t.id));
                set({
                    snapshot: {
                        ...snapshot,
                        transactions: hide ? remaining : mergeTransactions(visible, moved),
                        transactionsTotal: Math.max(
                            0,
                            (snapshot.transactionsTotal ?? visible.length) +
                                (hide ? -moved.length : moved.length),
                        ),
                    },
                    hiddenTx: hide ? mergeTransactions(hidden, moved) : remaining,
                });
            }
            restartActiveFill();
        },
        /** Delete a transaction for good. Also rolls back on failure, for the same
         * reason: a row that vanished from the ledger but not from the server would
         * quietly skew every total until a reload brought it back. */
        async deleteTransaction(txId) {
            const snapshot = requireSnapshot(get().snapshot);
            const gone = snapshot.transactions.find((t) => t.id === txId);
            if (!gone) return false;
            const epoch = epochs.session;
            const replacement = epochs.snapshotReplacement;
            const hiddenBefore = get().hiddenTx;
            set(removeTransactions(snapshot, hiddenBefore, new Set([txId])));
            if (isDemo()) return true;
            try {
                await api.deleteTx(txId);
                return true;
            } catch (e) {
                if (epoch !== epochs.session || replacement !== epochs.snapshotReplacement)
                    return false;
                set((state) => {
                    const current = requireSnapshot(state.snapshot);
                    const hidden = state.hiddenTx ?? [];
                    const previousCredits = new Map(
                        [...snapshot.transactions, ...(hiddenBefore ?? [])]
                            .filter((row) => row.refundOfId === gone.id)
                            .map((row) => [row.id, row]),
                    );
                    const restoredRefundIds = new Set([
                        ...(gone.refundIds ?? []),
                        ...previousCredits.keys(),
                    ]);
                    // Keep unloaded credits, but never reclaim one linked to a different purchase.
                    for (const row of [...current.transactions, ...hidden]) {
                        if (row.refundOfId != null) restoredRefundIds.delete(row.id);
                    }
                    const restoredGone = { ...gone, refundIds: [...restoredRefundIds] };
                    const repairRows = (rows: Transaction[]) =>
                        rows.map((transaction) => {
                            if (transaction.id === gone.refundOfId)
                                return {
                                    ...transaction,
                                    refundIds: [
                                        ...new Set([...(transaction.refundIds ?? []), gone.id]),
                                    ],
                                };
                            if (restoredRefundIds.has(transaction.id)) {
                                const previous = previousCredits.get(transaction.id);
                                if (!previous) return { ...transaction, refundOfId: gone.id };
                                return {
                                    ...transaction,
                                    refundOfId: gone.id,
                                    refundPartId: previous.refundPartId ?? null,
                                    categoryId: transaction.categoryId ?? previous.categoryId,
                                };
                            }
                            return transaction;
                        });
                    return {
                        snapshot: {
                            ...current,
                            transactions: mergeTransactions(repairRows(current.transactions), [
                                restoredGone,
                            ]),
                            transactionsTotal: current.transactionsTotal! + 1,
                        },
                        hiddenTx: state.hiddenTx == null ? null : repairRows(state.hiddenTx),
                        toast: {
                            title: "Failed to delete transaction",
                            theme: "danger",
                            content: String(e),
                        },
                    };
                });
                return false;
            }
        },
    };
}
