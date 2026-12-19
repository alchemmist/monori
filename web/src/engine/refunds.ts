import { z } from "zod";
import { amounts, number, utility } from "./kernel.js";
import type { Transaction } from "../types.js";

export function refundMerchantKey(value: string): string {
    const words = value.toLowerCase().match(/[a-zа-яё]+/g) ?? [];
    const refundLabels = new Set(["refund", "return", "возврат"]);
    return words.filter((word) => !refundLabels.has(word)).join(" ");
}

export function reserveRefunds(transactions: Transaction[], requests: [number, number[]][]) {
    const amountsById = new Map(transactions.map((t) => [t.id, t.amount]));
    const links = new Map<number, Set<number>>();
    for (const t of transactions) {
        if (t.refundOfId == null) continue;
        const ids = links.get(t.refundOfId) ?? new Set<number>();
        ids.add(t.id);
        links.set(t.refundOfId, ids);
    }
    const candidates = new Set(requests.flatMap(([, ids]) => ids));
    const purchases = transactions
        .filter((t) => candidates.has(t.id) || (t.refundIds?.length ?? 0) > 0)
        .map((t) => {
            const ids = new Set([...(t.refundIds ?? []), ...(links.get(t.id) ?? [])]);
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
