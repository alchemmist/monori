import type { Id, Transaction } from "../types.js";

/** Net only visible linked refunds, before filtering purchases by account or period.
 * Never use refundAmounts here: badge totals also include hidden transactions. */
export function netPurchases(transactions: Transaction[]): Transaction[] {
    const returned = new Map<Id, number>();
    for (const t of transactions) {
        if (t.refundOfId == null || t.transferId != null || t.amount <= 0) continue;
        returned.set(t.refundOfId, (returned.get(t.refundOfId) ?? 0) + t.amount);
    }
    if (!returned.size) return transactions;
    return transactions
        .filter((t) => t.refundOfId == null)
        .map((t) => {
            const refund = returned.get(t.id);
            return refund == null ? t : { ...t, amount: t.amount + refund };
        });
}

export function refundMerchantKey(value: string): string {
    const words = value.toLowerCase().match(/[a-zа-яё]+/g) ?? [];
    const refundLabels = new Set(["refund", "return", "возврат"]);
    return words.filter((word) => !refundLabels.has(word)).join(" ");
}
