import { mergeTransactions } from "./mergeTransactions.js";

import type { Id, Snapshot, Transaction } from "./types.js";
function reconcileHidden(
    current: Snapshot,
    hidden: Transaction[] | null,
    txId: Id,
    confirmed: boolean,
    rollback?: Transaction,
) {
    if (hidden === null) return null;
    if (current.transactions.some((t) => t.id === txId) || !confirmed)
        return rollback ? hidden : hidden.filter((t) => t.id !== txId);
    return rollback ? mergeTransactions(hidden, [{ ...rollback, hidden: true }]) : hidden;
}
export function visibilityFailure(
    current: Snapshot,
    hidden: Transaction[] | null,
    txId: Id,
    confirmed: boolean,
    content: string,
    rollback?: Transaction,
) {
    return {
        hiddenTx: reconcileHidden(current, hidden, txId, confirmed, rollback),
        toast: {
            title: rollback ? "Failed to unhide transaction" : "Failed to hide transaction",
            theme: "danger" as const,
            content,
        },
    };
}
