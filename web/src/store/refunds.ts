import { api } from "../api.js";
import type { ActionContext } from "./context.js";
import { z } from "zod";
import { utility } from "../engine/kernel.js";
import { enqueueRefund, refundMerchantKeys } from "../engine/refunds.js";
import { isTracking } from "./accounts.js";
import { epochs } from "./epochs.js";
import type { Id, Snapshot, Transaction, TransactionSplit } from "../types.js";
export interface RefundActions {
    refundSuggestions: (
        txId: Id,
        includeAll?: boolean,
        sourceUid?: string,
    ) => Promise<Transaction[]>;
    linkRefund: (
        txId: Id,
        originalId: Id,
        partUid?: string,
        source?: TransactionSplit,
    ) => Promise<void>;
    unlinkRefund: (txId: Id) => Promise<void>;
}
const refundMutationChain = new Map<Id, Promise<void>>();

export function clearRefundQueue() {
    refundMutationChain.clear();
}

export function createRefundActions({
    get,
    set,
    isDemo,
    requireSnapshot,
    sessionStamp,
}: Omit<ActionContext, "assertCurrentSession">): RefundActions {
    return {
        async refundSuggestions(txId, includeAll = false, sourceUid) {
            const snapshot = requireSnapshot(get().snapshot);
            if (!isDemo()) {
                const result =
                    sourceUid !== undefined
                        ? await api.refundSuggestions(txId, includeAll, sourceUid)
                        : await api.refundSuggestions(txId, includeAll);
                return result.rows;
            }
            const refund = snapshot.transactions.find((transaction) => transaction.id === txId);
            if (
                !refund ||
                refund.amount <= 0 ||
                refund.transferId != null ||
                (refund.splits?.length ?? 0) > 0
            )
                return [];
            const eligible = refundTargets(snapshot, refund);
            const [merchant, ...keys] = refundMerchantKeys([
                refund.description,
                ...snapshot.transactions.map((t) => t.description),
            ]);
            return snapshot.transactions
                .filter(
                    (transaction, index) =>
                        eligible[transaction.id] !== undefined &&
                        (includeAll ||
                            transaction.id === refund.refundOfId ||
                            (merchant !== "" && keys[index] === merchant) ||
                            -transaction.amount === refund.amount),
                )
                .map((t) =>
                    t.splits
                        ? {
                              ...t,
                              splits: t.splits.filter((p) =>
                                  eligible[t.id]!.includes(p.uid ?? String(p.id)),
                              ),
                          }
                        : t,
                )
                .reverse();
        },

        async linkRefund(txId, originalId, partUid, source) {
            const stamp = sessionStamp();
            const replacementEpoch = epochs.snapshotReplacement;
            return enqueueRefund(refundMutationChain, txId, async () => {
                if (
                    stamp.epoch !== epochs.session ||
                    replacementEpoch !== epochs.snapshotReplacement
                )
                    return;
                const before = requireSnapshot(get().snapshot);
                const refund = before.transactions.find((transaction) => transaction.id === txId);
                if (!refund) throw new Error("Refund transaction no longer exists");
                if (source) {
                    const linkSource = async () => {
                        if (source.uid == null || isDemo())
                            throw new Error("Select a saved split part");
                        await api.linkRefund(txId, originalId, partUid, source);
                        if (stamp.epoch !== epochs.session) return;
                        const error = await get().load({ preserveView: true });
                        if (error !== null)
                            get().notify({
                                title: "Refund saved. Reload to refresh transactions.",
                                content: error,
                                theme: "danger",
                            });
                        return;
                    };
                    return linkSource();
                }
                let refundOfId = originalId;
                let refundPartId = partUid ?? null;
                let categoryId: Id | null;
                if (isDemo()) {
                    const demoCategory = () => {
                        const original = before.transactions.find((t) => t.id === originalId);
                        if (!original) throw new Error("Purchase no longer exists");
                        if (partUid === undefined) categoryId = demoPurchaseCategory(original);
                        else {
                            const part = original.splits?.find(
                                (p) => (p.uid ?? String(p.id)) === partUid,
                            );
                            if (!part) throw new Error("Split part no longer exists");
                            categoryId = part.categoryId;
                        }
                        const eligible = refundTargets(before, refund)[originalId];
                        if (eligible?.includes(refundPartId) !== true)
                            throw new Error("Purchase no longer eligible for this refund");

                        return categoryId;
                    };

                    categoryId = demoCategory();
                } else {
                    const result =
                        partUid === undefined
                            ? await api.linkRefund(txId, originalId)
                            : await api.linkRefund(txId, originalId, partUid);
                    categoryId = result.categoryId;
                    refundOfId = result.refundOfId;
                    refundPartId = result.refundPartId ?? null;
                }
                if (
                    stamp.epoch !== epochs.session ||
                    replacementEpoch !== epochs.snapshotReplacement
                )
                    return;
                set((state) => {
                    const current = requireSnapshot(state.snapshot);
                    const updateRows = (rows: Transaction[]) =>
                        rows.map((transaction) => {
                            if (transaction.id === txId)
                                return {
                                    ...transaction,
                                    refundOfId,
                                    refundPartId,
                                    categoryId,
                                };
                            const withoutRefund = (transaction.refundIds ?? []).filter(
                                (refundId) => refundId !== txId,
                            );
                            if (transaction.id === refundOfId)
                                return { ...transaction, refundIds: [...withoutRefund, txId] };
                            return withoutRefund.length !== (transaction.refundIds ?? []).length
                                ? { ...transaction, refundIds: withoutRefund }
                                : transaction;
                        });
                    return {
                        snapshot: {
                            ...current,
                            transactions: updateRows(current.transactions),
                        },
                        hiddenTx: state.hiddenTx == null ? null : updateRows(state.hiddenTx),
                    };
                });
            });
        },

        async unlinkRefund(txId) {
            const stamp = sessionStamp();
            const replacementEpoch = epochs.snapshotReplacement;
            return enqueueRefund(refundMutationChain, txId, async () => {
                if (
                    stamp.epoch !== epochs.session ||
                    replacementEpoch !== epochs.snapshotReplacement
                )
                    return;
                const result = isDemo() ? { categoryId: null } : await api.unlinkRefund(txId);
                if (
                    stamp.epoch !== epochs.session ||
                    replacementEpoch !== epochs.snapshotReplacement
                )
                    return;
                set((state) => {
                    const current = requireSnapshot(state.snapshot);
                    const updateRows = (rows: Transaction[]) =>
                        rows.map((transaction) =>
                            transaction.id === txId
                                ? {
                                      ...transaction,
                                      refundOfId: null,
                                      refundPartId: null,
                                      categoryId: result.categoryId,
                                  }
                                : (transaction.refundIds ?? []).includes(txId)
                                  ? {
                                        ...transaction,
                                        refundIds: transaction.refundIds!.filter(
                                            (refundId) => refundId !== txId,
                                        ),
                                    }
                                  : transaction,
                        );
                    return {
                        snapshot: {
                            ...current,
                            transactions: updateRows(current.transactions),
                        },
                        hiddenTx: state.hiddenTx == null ? null : updateRows(state.hiddenTx),
                    };
                });
            });
        },
    };
}
function refundTargets(snapshot: Snapshot, refund: Transaction): Record<string, (string | null)[]> {
    type Target = [Id, string | null, number];
    const purchases: Target[] = [],
        linked: Target[] = [];
    if (refund.transferId != null || (refund.splits?.length ?? 0) > 0) return {};
    const currencies = new Map(snapshot.accounts.map((a) => [a.id, a.currency]));
    function eligible(t: Transaction) {
        return !(
            t.transferId != null ||
            t.date > refund.date ||
            currencies.get(t.accountId) !== currencies.get(refund.accountId) ||
            isTracking(snapshot, t.accountId) !== isTracking(snapshot, refund.accountId)
        );
    }

    for (const t of snapshot.transactions) {
        if (t.id === refund.id) continue;
        if (t.refundOfId != null) linked.push([t.refundOfId, t.refundPartId ?? null, t.amount]);
        if (!eligible(t)) continue;
        if (t.splits && Boolean(t.splits.length)) {
            for (const p of t.splits) purchases.push([t.id, p.uid ?? String(p.id), p.amount]);
        } else purchases.push([t.id, null, t.amount]);
    }
    return utility(z.record(z.string(), z.array(z.string().nullable())), {
        eligible: { credit: refund.amount, purchases, linked },
    });
}

// Older demo snapshots may omit the category entirely.
function demoPurchaseCategory(purchase: Partial<Transaction>): Id | null {
    return purchase.categoryId ?? null;
}
