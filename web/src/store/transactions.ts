import { localTables } from "../engine/localTable.js";
import { api } from "../api.js";
import type { ActionContext } from "./context.js";
import { epochs } from "./epochs.js";
import type {
    Id,
    Transaction,
    TransactionPatch,
    TransactionCreate,
    TransactionSplit,
} from "../types.js";
import { mergeTransactions, compareTx } from "../mergeTransactions.js";
import { isTracking } from "./accounts.js";
import type { SessionStamp } from "./context.js";
export interface TransactionActions {
    setTxCategory: (txId: Id, categoryId: Id | null) => void;
    addTransaction: (body: TransactionCreate) => Promise<Transaction>;
    updateTransaction: (txId: Id, patch: TransactionPatch) => Promise<void>;
    replaceTransactionSplits: (
        txId: Id,
        parts: Array<Omit<TransactionSplit, "id">>,
    ) => Promise<TransactionSplit[] | undefined>;
    setTxAccount: (txId: Id, accountId: Id) => void;
}
const TRANSACTION_PATCH_KEYS = [
    "date",
    "amount",
    "accountId",
    "description",
    "bankCategory",
    "mcc",
    "categoryId",
    "comment",
    "hidden",
] satisfies ReadonlyArray<keyof TransactionPatch>;

// Each optimistic transaction edit owns revisions for the fields it changes.
// A failed older request must never undo a newer edit to the same field.
let nextTxFieldRevision = 0;
let txFieldRevisions = new Map<Id, Map<keyof TransactionPatch, number>>();

let nextSplitRevision = 0;
const splitRevisions = new Map<Id, number>();

export function resetTransactionEdits() {
    nextTxFieldRevision = 0;
    txFieldRevisions = new Map();
}

export function createTransactionActions({
    get,
    set,
    isDemo,
    requireSnapshot,
    sessionStamp,
    currentSession,
    chainedPatchTx,
    restartActiveFill,
}: Pick<ActionContext, "get" | "set" | "isDemo" | "requireSnapshot" | "sessionStamp"> & {
    currentSession: (stamp: SessionStamp) => boolean;
    chainedPatchTx: (
        id: Id,
        patch: TransactionPatch | (() => TransactionPatch),
    ) => Promise<unknown>;
    restartActiveFill: () => void;
}): TransactionActions {
    return {
        setTxCategory(txId, categoryId) {
            void get().updateTransaction(txId, { categoryId: categoryId ?? null });
        },

        /** Record a transaction by hand. The row is merged straight into the loaded
         * ledger instead of reloading the whole snapshot, so entering a run of them
         * one after another never blanks the page or loses the scroll position —
         * every derived view (budget, analytics, balances) recomputes from the
         * snapshot anyway. Returns the created row. */
        async addTransaction(body) {
            const snapshot = requireSnapshot(get().snapshot);
            const row = {
                date: body.date,
                amount: body.amount,
                description: body.description ?? "",
                ...((body.currency ?? "") !== "" && { currency: body.currency }),
                ...((body.card ?? "") !== "" && { card: body.card }),
                bankCategory: body.bankCategory ?? "",
                mcc: "",
                categoryId: body.categoryId ?? null,
                accountId: body.accountId,
                transferId: null,
                comment: body.comment ?? "",
                source: "manual",
            };
            let id;
            if (isDemo()) {
                id = Math.max(0, ...snapshot.transactions.map((t) => t.id)) + 1;
            } else {
                ({ id } = await api.createTx(body));
            }
            const tx = { ...row, id };
            const current = requireSnapshot(get().snapshot);
            epochs.txMutation = {};
            set({
                snapshot: {
                    ...current,
                    transactions: mergeTransactions(current.transactions, [tx]),
                    transactionsTotal:
                        (current.transactionsTotal ?? current.transactions.length) + 1,
                },
            });
            // Creating a row shifts every older-page offset. Restart the fill so
            // its captured total and offsets cannot overwrite or skip this insert.
            restartActiveFill();
            return tx;
        },

        /** Edit a transaction's own fields — date, description, amount, comment.
         * Optimistic like every other ledger edit, but a failed save rolls the row
         * back: unlike a category, a wrong amount would keep every balance and
         * budget on the page lying until the next reload. A changed date moves the
         * row, so the ledger is re-sorted into canonical order. */
        async updateTransaction(txId, patch) {
            const local = get().snapshot && localTables.get(get().snapshot!);
            if (local) {
                const stamp = sessionStamp();
                await local.resume();
                if (!currentSession(stamp)) return;
            }
            const stamp = sessionStamp();
            const replacementEpoch = epochs.snapshotReplacement;
            const snapshot = requireSnapshot(get().snapshot);
            const before = snapshot.transactions.find((t) => t.id === txId);
            function editable(row: typeof before): row is Transaction {
                if (!row || (local && localTables.has(snapshot))) {
                    if (local)
                        get().notify({
                            title: "Transaction was not saved",
                            theme: "danger",
                            content: "Reload the transaction history and retry the edit.",
                        });
                    return false;
                }
                return true;
            }
            if (!editable(before)) return;
            const crossesBoundary = () => {
                if (
                    isDemo() &&
                    patch.accountId != null &&
                    isTracking(snapshot, before.accountId) !==
                        isTracking(snapshot, patch.accountId) &&
                    (before.refundOfId != null ||
                        snapshot.transactions.some((t) => t.refundOfId === txId) ||
                        get().hiddenTx?.some((t) => t.refundOfId === txId) === true)
                ) {
                    get().notify({
                        title: "Refunds cannot cross the budget boundary",
                        theme: "danger",
                    });
                    return true;
                }
                return false;
            };

            if (crossesBoundary()) return;
            function rejectRefund(amount: number | undefined) {
                if (before?.refundOfId != null && amount !== undefined && amount <= 0) {
                    set({
                        toast: {
                            title: "Failed to update transaction",
                            theme: "danger",
                            content: "A linked refund must remain positive",
                        },
                    });
                    return true;
                }
                return false;
            }

            if (rejectRefund(patch.amount)) return;
            const revision = (nextTxFieldRevision += 1);
            const revisions =
                txFieldRevisions.get(txId) ?? new Map<keyof TransactionPatch, number>();
            const patchKeys = TRANSACTION_PATCH_KEYS.filter((key) => patch[key] !== undefined);
            patchKeys.forEach((key) => revisions.set(key, revision));
            txFieldRevisions.set(txId, revisions);
            function linkedCategories() {
                return;
                patch.categoryId === undefined
                    ? new Map<number, Id | null>()
                    : new Map(
                          snapshot.transactions
                              .filter((transaction) => transaction.refundOfId === txId)
                              .map((transaction) => [transaction.id, transaction.categoryId]),
                      );
            }
            const refundCategories = linkedCategories();
            const rows = snapshot.transactions.map((transaction) => {
                if (transaction.id === txId) return { ...transaction, ...patch };
                if (refundCategories.has(transaction.id))
                    return { ...transaction, categoryId: patch.categoryId ?? null };
                return transaction;
            });
            rows.sort(compareTx);
            set({ snapshot: { ...snapshot, transactions: rows } });
            if (isDemo()) return;
            function releasePatch() {
                patchKeys.forEach((key) => {
                    if (revisions.get(key) === revision) revisions.delete(key);
                });
                if (!revisions.size) txFieldRevisions.delete(txId);
            }

            function publishAfterReload() {
                if (
                    stamp.epoch === epochs.session &&
                    replacementEpoch !== epochs.snapshotReplacement
                ) {
                    const current = requireSnapshot(get().snapshot);
                    const saved = Object.fromEntries(
                        patchKeys
                            .filter((key) => revisions.get(key) === revision)
                            .filter(
                                (key) =>
                                    key !== "categoryId" ||
                                    patch.categoryId === null ||
                                    current.categories.some(
                                        (category) => category.id === patch.categoryId,
                                    ),
                            )
                            .map((key) => [key, patch[key]]),
                    );
                    const transactions = current.transactions.map((transaction) => {
                        if (transaction.id === txId) return { ...transaction, ...saved };
                        if ("categoryId" in saved && transaction.refundOfId === txId)
                            return { ...transaction, categoryId: patch.categoryId ?? null };
                        return transaction;
                    });
                    set({ snapshot: { ...current, transactions: transactions.sort(compareTx) } });
                    restartActiveFill();
                }
            }

            try {
                await chainedPatchTx(
                    txId,
                    patch.categoryId === null ? { ...patch, categoryId: 0 } : patch,
                );
                publishAfterReload();
            } catch (e) {
                const undoPatch = () => {
                    if (stamp.epoch !== epochs.session) return;
                    set({
                        toast: {
                            title: "Failed to update transaction",
                            theme: "danger",
                            content: String(e),
                        },
                    });
                    if (replacementEpoch !== epochs.snapshotReplacement) return;
                    const cur = requireSnapshot(get().snapshot);
                    const undo = Object.fromEntries(
                        patchKeys
                            .filter((key) => revisions.get(key) === revision)
                            .map((key) => [key, before[key]]),
                    );
                    const back = cur.transactions
                        .map((transaction) => {
                            if (transaction.id === txId) return { ...transaction, ...undo };
                            const categoryId = refundCategories.get(transaction.id);
                            if (
                                categoryId === undefined ||
                                revisions.get("categoryId") !== revision ||
                                transaction.refundOfId !== txId
                            )
                                return transaction;
                            return { ...transaction, categoryId };
                        })
                        .sort(compareTx);
                    set({
                        snapshot: { ...cur, transactions: back },
                    });
                };
                undoPatch();
            } finally {
                releasePatch();
            }
        },

        async replaceTransactionSplits(txId, parts) {
            const snapshot = requireSnapshot(get().snapshot);
            const before = snapshot.transactions.find((transaction) => transaction.id === txId);
            if (!before) return;
            const optimistic = parts.map((part, index) => ({ id: `new-${index}`, ...part }));
            const update = (splits: TransactionSplit[]) =>
                snapshot.transactions.map((transaction) =>
                    transaction.id === txId
                        ? {
                              ...transaction,
                              categoryId: splits.length ? null : transaction.categoryId,
                              splits,
                          }
                        : transaction,
                );
            set({ snapshot: { ...snapshot, transactions: update(optimistic) } });
            if (isDemo()) return optimistic;
            const revision = ++nextSplitRevision;
            splitRevisions.set(txId, revision);
            try {
                const result = await api.replaceTxSplits(txId, parts);
                if (splitRevisions.get(txId) !== revision) return result.splits;
                const current = requireSnapshot(get().snapshot);
                set({
                    snapshot: {
                        ...current,
                        transactions: current.transactions.map((transaction) =>
                            transaction.id === txId
                                ? {
                                      ...transaction,
                                      categoryId: result.splits.length
                                          ? null
                                          : transaction.categoryId,
                                      splits: result.splits,
                                  }
                                : transaction,
                        ),
                    },
                });
                return result.splits;
            } catch (error) {
                if (splitRevisions.get(txId) === revision) {
                    const current = requireSnapshot(get().snapshot);
                    set({
                        snapshot: {
                            ...current,
                            transactions: current.transactions.map((transaction) =>
                                transaction.id === txId
                                    ? {
                                          ...transaction,
                                          categoryId: before.categoryId,
                                          splits: before.splits ?? [],
                                      }
                                    : transaction,
                            ),
                        },
                    });
                }
                throw error;
            } finally {
                if (splitRevisions.get(txId) === revision) splitRevisions.delete(txId);
            }
        },

        setTxAccount(txId, accountId) {
            void get().updateTransaction(txId, { accountId });
        },
    };
}
