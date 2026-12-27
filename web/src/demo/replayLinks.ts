import { api } from "../api.js";
import type { Id, Transaction } from "../types.js";
import { demoSnapshot } from "./demoData.js";

export const importDate = (date: string) => (date.includes("T") ? date : `${date}T12:00:00`);

/** Resolve only unambiguous rows in the marked demo accounts. Preserve later human edits. */
export async function replayLinks(
    existing: Transaction[],
    accounts: Map<Id, Id>,
    categories: Map<Id, Id>,
) {
    const rows = new Map<Id, Transaction>();
    for (const source of demoSnapshot.transactions) {
        if (
            source.transferId != null ||
            !(
                source.comment ||
                (source.splits?.length ?? 0) > 0 ||
                source.refundOfId != null ||
                (source.refundIds?.length ?? 0) > 0
            )
        )
            continue;
        const account = accounts.get(source.accountId);
        const matches = existing.filter(
            (t) =>
                t.accountId === account &&
                t.transferId == null &&
                t.hidden !== true &&
                t.source === "import" &&
                t.amount === source.amount &&
                t.date === importDate(source.date) &&
                t.description === source.description,
        );
        if (matches.length === 1) rows.set(source.id, matches[0]!);
    }
    for (const source of demoSnapshot.transactions) {
        const target = rows.get(source.id);
        if (!target) continue;
        if (source.comment && !target.comment)
            await api.patchTx(target.id, { comment: source.comment });
        if (
            source.splits != null &&
            source.splits.length > 0 &&
            (target.splits?.length ?? 0) === 0 &&
            target.categoryId == null
        ) {
            await api.replaceTxSplits(
                target.id,
                source.splits.map((part) => ({
                    categoryId: categories.get(part.categoryId)!,
                    amount: part.amount,
                    comment: part.comment,
                })),
            );
        }
        if (source.refundOfId != null && target.refundOfId == null && target.categoryId == null) {
            const original = rows.get(source.refundOfId);
            if (original) await api.linkRefund(target.id, original.id);
        }
    }
}
