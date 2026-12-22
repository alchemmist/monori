import { z } from "zod";
import { amounts, number, utility } from "./kernel.js";
import type { Transaction } from "../types.js";

export function refundMerchantKeys(descriptions: string[]) {
    return utility(z.array(z.string()).length(descriptions.length), { refund_keys: descriptions });
}

export function reserveRefunds(transactions: Transaction[], requests: [number, number[]][]) {
    const byId = new Map(transactions.map((t) => [t.id, t]));
    const links = new Map<Transaction["refundOfId"], Set<number>>();
    for (const t of transactions) links.set(t.id, new Set(t.refundIds));
    for (const t of transactions) links.get(t.refundOfId)?.add(t.id);
    const candidates = new Set(requests.flatMap(([, ids]) => ids));
    const purchases = transactions
        .filter((t) => candidates.has(t.id) || links.get(t.id)!.size > 0)
        .map((t) => {
            const ids = links.get(t.id)!;
            const linked = [...ids].map((id) =>
                (byId.get(id)?.splits?.length ?? 0) > 0
                    ? (t.refundAmounts?.[id] ?? 0)
                    : (byId.get(id)?.amount ?? t.refundAmounts?.[id] ?? 0),
            );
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
