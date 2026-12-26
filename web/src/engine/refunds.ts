import { z } from "zod";
import { amounts, number, utility } from "./kernel.js";
import type { Id, Transaction } from "../types.js";

export function refundMerchantKeys(descriptions: string[]) {
    return utility(z.array(z.string()).length(descriptions.length), { refund_keys: descriptions });
}

export function reserveRefunds(transactions: Transaction[], requests: [number, number[]][]) {
    const amountsById = new Map(transactions.map((t) => [t.id, t.amount]));
    const links = new Map<Transaction["refundOfId"], Set<number>>();
    for (const t of transactions) links.set(t.id, new Set(t.refundIds));
    for (const t of transactions) links.get(t.refundOfId)?.add(t.id);
    const candidates = new Set(requests.flatMap(([, ids]) => ids));
    const purchases = transactions
        .filter((t) => candidates.has(t.id) || links.get(t.id)!.size > 0)
        .map((t) => {
            const ids = links.get(t.id)!;
            const linked = [...ids].map((id) => amountsById.get(id) ?? t.refundAmounts?.[id] ?? 0);
            return [t.id, t.amount, linked];
        });
    const plan = utility(
        z.object({ targets: z.array(z.number().int().nullable()), totals: amounts }),
        { reserve: { purchases, requests } },
    );
    return {
        targets: plan.targets,
        totals: Object.fromEntries(Object.entries(plan.totals).map(([key, v]) => [key, number(v)])),
    };
}

/** Only the tail owns cleanup: another edit may already be queued for this credit. */
export function enqueueRefund(pending: Map<Id, Promise<void>>, id: Id, edit: () => Promise<void>) {
    const previous = pending.get(id) ?? Promise.resolve();
    const next = previous.then(edit, edit).finally(() => {
        if (pending.get(id) === next) pending.delete(id);
    });
    pending.set(id, next);
    return next;
}
