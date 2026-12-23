import { nativeSnapshots } from "./ledger.js";
import { z } from "zod";
import type { Snapshot, Transaction, TransactionSplit } from "../types.js";

export type EffectiveTransaction = Omit<Transaction, "id"> & {
    id: number | string;
    parentId?: number;
    splitId?: number | string;
};

/** Replace split containers with their categorized parts for derived calculations. */
export function splitPartTransaction(
    transaction: Transaction,
    part: TransactionSplit,
): EffectiveTransaction {
    return {
        ...transaction,
        id: `${transaction.id}:${part.id}`,
        parentId: transaction.id,
        splitId: part.id,
        categoryId: part.categoryId,
        amount: part.amount,
        comment: part.comment,
        splits: [],
    };
}

export function effectiveTransactions(transactions: Transaction[] = []): EffectiveTransaction[] {
    return transactions.flatMap((transaction) => {
        if (transaction.splits == null || transaction.splits.length === 0) return transaction;
        return transaction.splits.map((part) => splitPartTransaction(transaction, part));
    });
}

export function categoryUsage(snapshot: Snapshot) {
    const ledger = nativeSnapshots.get(snapshot);
    if (ledger)
        return new Map(
            z.array(z.tuple([z.number().int(), z.number().int()])).parse(ledger.category_usage()),
        );
    const { transactions, budgetView } = snapshot;
    if (budgetView)
        return new Map(Object.entries(budgetView.counts).map(([id, count]) => [Number(id), count]));
    const m = new Map<number, number>();
    for (const t of effectiveTransactions(transactions)) {
        if (t.categoryId != null) m.set(t.categoryId, (m.get(t.categoryId) ?? 0) + 1);
    }
    return m;
}
