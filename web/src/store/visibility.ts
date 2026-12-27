import { api } from "../api.js";
import type { ActionContext } from "./context.js";
import { epochs } from "./epochs.js";
import type { Id, Transaction, TransactionPatch } from "../types.js";
import { mergeTransactions, compareTx } from "../mergeTransactions.js";
import { visibilityFailure } from "../hiddenTransactions.js";
export interface VisibilityActions {
    loadHiddenTx: () => Promise<void>;
    hideTx: (txId: Id, describeError?: (error: unknown) => string) => void;
    unhideTx: (txId: Id, describeError?: (error: unknown) => string) => void;
}
/** Each hidden-list read owns its response; session changes invalidate old reads. */
let hiddenRequest: object | null = null;
let hiddenRevisions = new Map<
    Id,
    { revision: { hidden: boolean; row: Transaction }; confirmedHidden: boolean }
>();

export function hasPendingHiddenRead() {
    return hiddenRequest === epochs.hidden;
}
export function resetVisibility() {
    hiddenRevisions = new Map();
}
export function createVisibilityActions({
    sessionStamp,
    get,
    set,
    isDemo,
    requireSnapshot,
    chainedPatchTx,
    restartActiveFill,
}: Pick<ActionContext, "get" | "set" | "isDemo" | "requireSnapshot" | "sessionStamp"> & {
    chainedPatchTx: (
        id: Id,
        patch: TransactionPatch | (() => TransactionPatch),
    ) => Promise<unknown>;
    restartActiveFill: () => void;
}): VisibilityActions {
    async function rollbackVisibility(
        txId: Id,
        visibility: NonNullable<ReturnType<typeof hiddenRevisions.get>>,
        revision: typeof visibility.revision,
        token: string | null,
        replacementEpoch: typeof epochs.snapshotReplacement,
        content: () => string,
        rollback?: Transaction,
    ) {
        if (!(
            hiddenRevisions.get(txId) === visibility &&
            visibility.revision === revision &&
            token === localStorage.getItem("monori_token")
        ))
            return;
        const { snapshot, hiddenTx, loadHiddenTx } = get();
        const current = requireSnapshot(snapshot);
        if (replacementEpoch !== epochs.snapshotReplacement) {
            set(
                visibilityFailure(
                    current,
                    hiddenTx,
                    txId,
                    visibility.confirmedHidden,
                    content(),
                    rollback,
                ),
            );
            hiddenRevisions.delete(txId);
            await loadHiddenTx();
            return;
        }
        const toast = {
            title: rollback ? "Failed to unhide transaction" : "Failed to hide transaction",
            theme: "danger" as const,
            content: content(),
        };
        if (rollback && visibility.confirmedHidden) {
            set({
                snapshot: {
                    ...current,
                    transactions: current.transactions.filter((row) => row.id !== txId),
                    transactionsTotal: Math.max(0, (current.transactionsTotal ?? 1) - 1),
                },
                hiddenTx: [...(hiddenTx ?? []), { ...rollback, hidden: true }].sort(compareTx),
                toast,
            });
        } else if (!rollback && !visibility.confirmedHidden) {
            set({
                snapshot: {
                    ...current,
                    transactions: mergeTransactions(current.transactions, [revision.row]),
                    transactionsTotal: (current.transactionsTotal ?? 0) + 1,
                },
                hiddenTx: (hiddenTx ?? []).filter((row) => row.id !== txId),
                toast,
            });
        } else set({ toast });
    }

    return {
        async loadHiddenTx() {
            if (isDemo()) {
                if (!get().hiddenTx) set({ hiddenTx: [] });
                return;
            }
            sessionStamp();
            const epoch = (hiddenRequest = epochs.hidden = {});
            const mutationEpoch = epochs.txMutation;
            function reconcile(rows: Transaction[]) {
                for (const [id, visibility] of hiddenRevisions) {
                    const existing = rows.find((row) => row.id === id);
                    rows = rows.filter((row) => row.id !== id);
                    if (visibility.revision.hidden) {
                        const row =
                            existing ??
                            requireSnapshot(get().snapshot).transactions.find(
                                (transaction) => transaction.id === id,
                            ) ??
                            visibility.revision.row;
                        rows.push({ ...row, hidden: true });
                    }
                }

                return rows;
            }

            try {
                async function readHidden() {
                    const rows: Transaction[] = [];
                    for (;;) {
                        const page = await api.hiddenTx(rows.length);
                        if (epoch !== epochs.hidden) return;
                        if (mutationEpoch !== epochs.txMutation) return await get().loadHiddenTx();
                        rows.push(...page.rows);
                        if (rows.length >= page.total || page.rows.length === 0) break;
                    }
                    return rows;
                }
                const pending = await readHidden();
                if (!pending) return;
                let rows = pending;
                rows = reconcile(rows);
                set({ hiddenTx: rows.sort(compareTx) });
            } catch (e) {
                if (epoch !== epochs.hidden) return;
                set({
                    toast: {
                        title: "Failed to load hidden transactions",
                        theme: "danger",
                        content: String(e),
                    },
                });
            } finally {
                if (hiddenRequest === epoch) hiddenRequest = null;
            }
        },

        hideTx(txId, describeError = String) {
            const stamp = sessionStamp();
            const replacementEpoch = epochs.snapshotReplacement;
            const { hiddenTx } = get();
            const snapshot = requireSnapshot(get().snapshot);
            const t = snapshot.transactions.find((x) => x.id === txId);
            if (!t) return;
            const revision = { hidden: true, row: t };
            const visibility = hiddenRevisions.get(txId) ?? { revision, confirmedHidden: false };
            visibility.revision = revision;
            hiddenRevisions.set(txId, visibility);
            set({
                snapshot: {
                    ...snapshot,
                    transactions: snapshot.transactions.filter((x) => x.id !== txId),
                    transactionsTotal: Math.max(0, (snapshot.transactionsTotal ?? 1) - 1),
                },
                hiddenTx: [
                    ...(hiddenTx ?? []).filter((row) => row.id !== txId),
                    { ...t, hidden: true },
                ].sort(compareTx),
            });
            if (isDemo()) {
                hiddenRevisions.delete(txId);
                return;
            }
            function confirm(hidden: boolean) {
                if (
                    stamp.token !== localStorage.getItem("monori_token") ||
                    hiddenRevisions.get(txId) !== visibility
                )
                    return false;
                visibility.confirmedHidden = hidden;
                if (visibility.revision !== revision) return false;
                return true;
            }

            void (async () => {
                try {
                    await chainedPatchTx(txId, { hidden: true });
                    if (!confirm(true)) return;
                    const current = requireSnapshot(get().snapshot);
                    const currentRow = current.transactions.find((row) => row.id === txId);
                    if (currentRow) {
                        set({
                            snapshot: {
                                ...current,
                                transactions: current.transactions.filter((row) => row.id !== txId),
                                transactionsTotal:
                                    (current.transactionsTotal ?? current.transactions.length) - 1,
                            },
                            hiddenTx: [
                                ...(get().hiddenTx ?? []).filter((row) => row.id !== txId),
                                { ...currentRow, hidden: true },
                            ].sort(compareTx),
                        });
                    } else if (
                        replacementEpoch !== epochs.snapshotReplacement &&
                        current.transactions.length <
                            (current.transactionsTotal ?? current.transactions.length)
                    ) {
                        const error = await get().load({ preserveView: true });
                        if (
                            error !== null &&
                            hiddenRevisions.get(txId) === visibility &&
                            visibility.revision === revision
                        )
                            get().notify({
                                title: "Transaction hidden, but refresh failed",
                                theme: "warning",
                                content: `${error} Reload the page to refresh transactions.`,
                            });
                        return;
                    }
                    restartActiveFill();
                } catch (e) {
                    await rollbackVisibility(
                        txId,
                        visibility,
                        revision,
                        stamp.token,
                        replacementEpoch,
                        () => describeError(e),
                    );
                } finally {
                    releaseVisibility(txId, visibility, revision);
                }
            })();
        },

        unhideTx(txId, describeError = String) {
            const stamp = sessionStamp();
            let replacementEpoch = epochs.snapshotReplacement;
            const { hiddenTx } = get();
            const snapshot = requireSnapshot(get().snapshot);
            const t = (hiddenTx ?? []).find((x) => x.id === txId);
            if (!t || !hiddenTx) return;
            const revision = { hidden: false, row: t };
            const visibility = hiddenRevisions.get(txId) ?? { revision, confirmedHidden: true };
            visibility.revision = revision;
            hiddenRevisions.set(txId, visibility);
            set({
                snapshot: {
                    ...snapshot,
                    transactions: mergeTransactions(snapshot.transactions, [
                        { ...t, hidden: false },
                    ]),
                    transactionsTotal: (snapshot.transactionsTotal ?? 0) + 1,
                },
                hiddenTx: hiddenTx.filter((x) => x.id !== txId),
            });
            if (isDemo()) {
                hiddenRevisions.delete(txId);
                return;
            }
            let rollbackRow = t;
            function confirm(hidden: boolean) {
                if (
                    stamp.token !== localStorage.getItem("monori_token") ||
                    hiddenRevisions.get(txId) !== visibility
                )
                    return false;
                visibility.confirmedHidden = hidden;
                if (visibility.revision !== revision) return false;
                return true;
            }

            void (async () => {
                try {
                    await chainedPatchTx(txId, () => {
                        replacementEpoch = epochs.snapshotReplacement;
                        rollbackRow =
                            requireSnapshot(get().snapshot).transactions.find(
                                (row) => row.id === txId,
                            ) ?? t;
                        return { hidden: false };
                    });
                    if (!confirm(false)) return;
                    const current = requireSnapshot(get().snapshot);
                    if (
                        current.transactions.length <
                        (current.transactionsTotal ?? current.transactions.length)
                    ) {
                        const error = await get().load({ preserveView: true });
                        if (
                            error !== null &&
                            hiddenRevisions.get(txId) === visibility &&
                            visibility.revision === revision
                        )
                            get().notify({
                                title: "Transaction restored, but refresh failed",
                                theme: "warning",
                                content: `${error} Reload the page to refresh transactions.`,
                            });
                        return;
                    }
                    if (!current.transactions.some((row) => row.id === txId)) {
                        set({
                            snapshot: {
                                ...current,
                                transactions: mergeTransactions(current.transactions, [
                                    { ...rollbackRow, hidden: false },
                                ]),
                                transactionsTotal:
                                    (current.transactionsTotal ?? current.transactions.length) + 1,
                            },
                        });
                    }
                    restartActiveFill();
                } catch (e) {
                    await rollbackVisibility(
                        txId,
                        visibility,
                        revision,
                        stamp.token,
                        replacementEpoch,
                        () => describeError(e),
                        rollbackRow,
                    );
                } finally {
                    releaseVisibility(txId, visibility, revision);
                }
            })();
        },
    };
}

function releaseVisibility(
    txId: Id,
    visibility: NonNullable<ReturnType<typeof hiddenRevisions.get>>,
    revision: typeof visibility.revision,
) {
    if (hiddenRevisions.get(txId) === visibility && visibility.revision === revision)
        hiddenRevisions.delete(txId);
}
