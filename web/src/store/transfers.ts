import { api } from "../api.js";
import { compareTx } from "../mergeTransactions.js";
import type { SessionStamp } from "./context.js";
import { epochs } from "./epochs.js";
import { invalidatePendingSnapshot } from "./loading.js";
import type {
    Id,
    Snapshot,
    Transaction,
    TransferCreate,
    TransferReview,
    TransferSuggestion,
} from "../types.js";

export interface TransferActions {
    convertToTransfer: (
        txId: Id,
        accountId: Id,
    ) => Promise<{ transferId: string; refreshError: string | null }>;
    createTransfer: (body: TransferCreate) => Promise<string>;
    linkTransfer: (outTxId: Id, inTxId: Id, accounts?: TransferReview) => Promise<string>;
    splitTransfer: (transferId: string | string[]) => Promise<void>;
    deleteTransferWithLegs: (transferId: string) => Promise<void>;
    transferSuggestions: () => Promise<{ rows: TransferSuggestion[]; transactions: Transaction[] }>;
    dismissTransferSuggestion: (outTxId: Id, inTxId: Id) => Promise<void>;
    detectTransfers: () => Promise<{ merged: string[]; suggested: number }>;
}

interface TransferContext {
    sessionStamp: () => SessionStamp;
    currentSession: (stamp: SessionStamp) => boolean;
    get: () => {
        snapshot: Snapshot | null;
        hiddenTx: Transaction[] | null;
        txProgress: { loaded: number; total: number } | null;
        load(options?: { preserveView: boolean }): Promise<string | null>;
    };
    set: (update: { snapshot: Snapshot }) => void;
    isDemo: () => boolean;
    requireSnapshot: () => Snapshot;
    restartActiveFill: () => void;
    afterPendingMutation: <T>(
        id: Id,
        action: (assertSession: () => void) => Promise<T>,
    ) => Promise<T>;
}

export function createTransferActions({
    sessionStamp,
    currentSession,
    get,
    set,
    isDemo,
    requireSnapshot,
    restartActiveFill,
    afterPendingMutation,
}: TransferContext): TransferActions {
    return {
        async convertToTransfer(txId, accountId) {
            if (!isDemo()) {
                return afterPendingMutation(txId, async (assertSession) => {
                    const { transferId } = await api.convertToTransfer(txId, accountId);
                    assertSession();
                    const refreshError = await get().load({ preserveView: true });
                    return { transferId, refreshError };
                });
            }
            const snapshot = requireSnapshot();
            const original = snapshot.transactions.find((t) => t.id === txId);
            function ineligible(original: Transaction) {
                return (
                    original.amount === 0 ||
                    original.source === "adjustment" ||
                    original.transferId != null ||
                    (original.splits?.length ?? 0) > 0 ||
                    original.refundOfId != null ||
                    (original.refundIds?.length ?? 0) > 0
                );
            }

            if (
                !original ||
                ineligible(original) ||
                original.accountId === accountId ||
                !snapshot.accounts.some((a) => a.id === accountId && !a.archived)
            )
                throw new Error("This transaction cannot become a transfer");
            const id =
                Math.max(
                    0,
                    ...snapshot.transactions.map((t) => t.id),
                    ...(get().hiddenTx ?? []).map((t) => t.id),
                ) + 1;
            const transferId = `demo-convert-${id}`;
            const paired: Transaction = {
                id,
                accountId,
                amount: -original.amount,
                date: original.date,
                description: "Transfer",
                bankCategory: "",
                categoryId: null,
                transferId,
                comment: original.comment,
                source: "transfer",
            };
            set({
                snapshot: {
                    ...snapshot,
                    transactionsTotal:
                        (snapshot.transactionsTotal ?? snapshot.transactions.length) + 1,
                    transactions: [
                        ...snapshot.transactions.map((t) =>
                            t.id === txId ? { ...t, transferId, categoryId: null } : t,
                        ),
                        paired,
                    ].sort(compareTx),
                    transfers: [
                        ...snapshot.transfers,
                        {
                            id: transferId,
                            outTxId: Math.sign(original.amount) === 1 ? id : txId,
                            inTxId: Math.sign(original.amount) === 1 ? txId : id,
                            origin: "manual",
                            note: original.comment,
                            outCategoryId:
                                Math.sign(original.amount) === 1 ? null : original.categoryId,
                            inCategoryId:
                                Math.sign(original.amount) === 1 ? original.categoryId : null,
                        },
                    ],
                },
            });
            return { transferId, refreshError: null };
        },

        async createTransfer(body) {
            if (isDemo()) {
                const snapshot = requireSnapshot();
                const nextId = Math.max(0, ...snapshot.transactions.map((t) => t.id)) + 1;
                const transferId = `demo-${nextId}`;
                const rows = [
                    { accountId: body.fromAccountId, amount: -body.amount },
                    { accountId: body.toAccountId, amount: body.amount },
                ].map((r, i) => ({
                    id: nextId + i,
                    date: body.date,
                    amount: r.amount,
                    description: "Transfer",
                    bankCategory: "",
                    mcc: "",
                    categoryId: null,
                    accountId: r.accountId,
                    transferId,
                    comment: body.comment ?? "",
                    source: "transfer",
                }));
                const entity = {
                    id: transferId,
                    outTxId: rows[0]!.id,
                    inTxId: rows[1]!.id,
                    origin: "manual",
                    note: body.comment ?? "",
                    createdAt: body.date,
                };
                set({
                    snapshot: {
                        ...snapshot,
                        transactions: [...snapshot.transactions, ...rows],
                        transfers: [...snapshot.transfers, entity],
                    },
                });
                return transferId;
            }
            const { transferId } = await api.createTransfer(body);
            await get().load();
            return transferId;
        },

        /** Keep both bank rows and save their original categories for a later split. */
        async linkTransfer(outTxId, inTxId, accounts) {
            const stamp = isDemo() ? null : sessionStamp();
            const replacementEpoch = epochs.snapshotReplacement;
            const transferId = stamp
                ? (await api.linkTransfer({ outTxId, inTxId, ...accounts })).transferId
                : `demo-link-${outTxId}-${inTxId}`;
            if (stamp) {
                if (!currentSession(stamp)) return transferId;
                invalidatePendingSnapshot();
            }
            // Read after the request so concurrent merges build on the latest ledger.
            const { snapshot, txProgress } = get();
            const out = snapshot?.transactions.find((t) => t.id === outTxId);
            const incoming = snapshot?.transactions.find((t) => t.id === inTxId);
            const sameAccount =
                (accounts?.fromAccountId ?? out?.accountId) ===
                (accounts?.toAccountId ?? incoming?.accountId);
            function needsReload() {
                return Boolean(
                    stamp &&
                    (replacementEpoch !== epochs.snapshotReplacement ||
                        accounts ||
                        txProgress ||
                        !out ||
                        !incoming ||
                        sameAccount),
                );
            }

            if (needsReload()) {
                await get().load();
                return transferId;
            }
            if (!snapshot || !out || !incoming) throw new Error("Both transactions must be loaded");
            if (sameAccount) throw new Error("Choose two different accounts");
            set({
                snapshot: {
                    ...snapshot,
                    transactions: snapshot.transactions.map((t) =>
                        t.id === outTxId || t.id === inTxId
                            ? {
                                  ...t,
                                  accountId:
                                      (t.id === outTxId
                                          ? accounts?.fromAccountId
                                          : accounts?.toAccountId) ?? t.accountId,
                                  transferId,
                                  categoryId: null,
                              }
                            : t,
                    ),
                    transfers: [
                        ...snapshot.transfers,
                        {
                            id: transferId,
                            outTxId,
                            inTxId,
                            origin: "manual",
                            note: "",
                            outCategoryId: out.categoryId,
                            inCategoryId: incoming.categoryId,
                        },
                    ],
                },
            });
            return transferId;
        },

        /** Split a transfer back into two ordinary transactions. Nothing is
         * deleted: to remove the money as well, delete the two rows afterwards. */
        async splitTransfer(transferId) {
            const ids = new Set(Array.isArray(transferId) ? transferId : [transferId]);
            if (!isDemo()) {
                let completed = 0;
                let failure: string | null = null;
                for (const id of ids) {
                    try {
                        await api.splitTransfer(id);
                        completed++;
                    } catch (error) {
                        failure = `${completed} of ${ids.size} transfers split. ${String(error)}`;
                        break;
                    }
                }
                const refreshError = await get().load({ preserveView: true });
                if (refreshError !== null) {
                    const result = failure ?? "All selected transfers were split.";
                    throw new Error(`${result} Refresh failed: ${refreshError}. Reload the page.`);
                }
                if (failure !== null) throw new Error(failure);
                return;
            }
            const snapshot = requireSnapshot();
            const selectedIds: ReadonlySet<Transaction["transferId"]> = ids;
            const transfers = new Map<Transaction["transferId"], Snapshot["transfers"][number]>(
                snapshot.transfers.map((t) => [t.id, t]),
            );
            set({
                snapshot: {
                    ...snapshot,
                    transactions: snapshot.transactions.map((t) => {
                        if (!selectedIds.has(t.transferId)) return t;
                        const transfer = transfers.get(t.transferId);
                        const savedCategory =
                            t.id === transfer?.outTxId
                                ? transfer.outCategoryId
                                : t.id === transfer?.inTxId
                                  ? transfer.inCategoryId
                                  : undefined;
                        return {
                            ...t,
                            transferId: null,
                            categoryId: savedCategory === undefined ? t.categoryId : savedCategory,
                        };
                    }),
                    transfers: snapshot.transfers.filter((x) => !ids.has(x.id)),
                },
            });
        },

        /** Split, then delete both rows — the one path that really removes the
         * money. Kept separate from splitTransfer so nothing can destroy a bank's
         * own transactions by accident. */
        async deleteTransferWithLegs(transferId) {
            const transactions = requireSnapshot().transactions;
            let deleted: number;
            if (isDemo()) {
                deleted = transactions.filter(
                    (transaction) => transaction.transferId === transferId,
                ).length;
            } else {
                const stamp = sessionStamp();
                const replacementEpoch = epochs.snapshotReplacement;
                deleted = (await api.deleteTransferWithLegs(transferId)).deleted;
                if (!currentSession(stamp)) return;
                invalidatePendingSnapshot();
                if (replacementEpoch !== epochs.snapshotReplacement) {
                    await get().load();
                    return;
                }
            }
            const snapshot = requireSnapshot();
            set({
                snapshot: {
                    ...snapshot,
                    transactions: snapshot.transactions.filter((t) => t.transferId !== transferId),
                    transfers: snapshot.transfers.filter((x) => x.id !== transferId),
                    transactionsTotal: Math.max(
                        0,
                        (snapshot.transactionsTotal ?? snapshot.transactions.length) - deleted,
                    ),
                },
            });
            restartActiveFill();
        },

        /** Pairs the server thinks are transfers but is not sure enough to merge
         * unasked. Detection lives on the server so the rule has exactly one
         * implementation; the demo dataset ships its transfers already merged. */
        async transferSuggestions() {
            if (isDemo()) return { rows: [], transactions: [] };
            return api.transferSuggestions();
        },

        async dismissTransferSuggestion(outTxId, inTxId) {
            if (isDemo()) return;
            await api.dismissTransferSuggestion({ outTxId, inTxId });
        },

        async detectTransfers() {
            if (isDemo()) return { merged: [], suggested: 0 };
            const result = await api.detectTransfers();
            if (result.merged.length) await get().load();
            return result;
        },
    };
}
