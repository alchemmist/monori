import { amounts, utility, number } from "./engine/kernel.js";
/**
 * Union two keyword lists the way the server does: case-insensitive dedupe,
 * target's own keys first, order otherwise preserved.
 */
export function unionKeywords(a: string | null | undefined, b: string | null | undefined): string {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const raw of [...String(a ?? "").split("|"), ...String(b ?? "").split("|")]) {
        const kw = raw.trim();
        const key = kw.toLowerCase();
        if (kw && !seen.has(key)) {
            seen.add(key);
            out.push(kw);
        }
    }
    return out.join("|");
}

/**
 * Apply a category merge to a snapshot, mirroring POST /categories/{id}/merge:
 * transactions move to the target, keywords are unioned, budgets are summed per
 * month, the source disappears. Budgets are summed rather than dropped because
 * the spending moves across too — losing the plan would fake a retroactive
 * overspend on the target.
 */
export function mergeCategories(snapshot: Snapshot, sourceId: Id, targetId: Id): Snapshot {
    if (sourceId === targetId) return snapshot;
    const source = snapshot.categories.find((c) => c.id === sourceId);
    const target = snapshot.categories.find((c) => c.id === targetId);
    if (!source || !target) return snapshot;

    const combined = utility(amounts, {
        combine: snapshot.budgets
            .filter((cell) => cell.categoryId === sourceId || cell.categoryId === targetId)
            .map((cell) => [cell.year, cell.month, cell.amount]),
    });
    const budgets = snapshot.budgets.filter(
        (cell) => cell.categoryId !== sourceId && cell.categoryId !== targetId,
    );
    for (const [period, amount] of Object.entries(combined))
        budgets.push({
            categoryId: targetId,
            year: +period.slice(0, 4),
            month: +period.slice(5),
            amount: number(amount),
        });
    return {
        ...snapshot,
        categories: snapshot.categories
            .filter((c) => c.id !== sourceId)
            .map((c) =>
                c.id === targetId
                    ? { ...c, keywords: unionKeywords(c.keywords, source.keywords) }
                    : c,
            ),
        budgets,
        transfers: snapshot.transfers.map((t) => {
            const transfer = { ...t };
            if (transfer.outCategoryId === sourceId) transfer.outCategoryId = targetId;
            if (transfer.inCategoryId === sourceId) transfer.inCategoryId = targetId;
            return transfer;
        }),
        transactions: snapshot.transactions.map((t) => ({
            ...t,
            ...(t.categoryId === sourceId ? { categoryId: targetId } : {}),
            ...(t.splits
                ? {
                      splits: t.splits.map((part) =>
                          part.categoryId === sourceId ? { ...part, categoryId: targetId } : part,
                      ),
                  }
                : {}),
        })),
    };
}
import type { Id, Snapshot } from "./types.js";
