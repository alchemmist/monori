import { goalProgress } from "./goals.js";
import type { BudgetCell, Id, Snapshot } from "../types.js";
import type { BudgetMonth, BudgetYearResult } from "./budget.js";

function average(history: (BudgetMonth | undefined)[], field: "budgeted" | "outflows") {
    let total = 0n;
    for (const cell of history) {
        if (!cell) return undefined;
        total += BigInt(cell[field]);
    }
    const mean = Number((total + (total < 0n ? -1n : 1n)) / 3n);
    return field === "outflows" ? Math.max(0, -mean) : mean;
}

function unavailablePlan(unavailable: string) {
    return { cells: [], available: null, unavailable };
}

export function quickBudget(
    snapshot: Snapshot,
    range: Map<number, BudgetYearResult>,
    year: number,
    month: number,
    scope: { groupId?: Id; categoryId?: Id } = {},
) {
    const groups = new Map(snapshot.groups.map((group) => [group.id, group.kind]));
    const categories = snapshot.categories.filter(({ id, groupId, archived }) => {
        const kind = groups.get(groupId);
        if (archived || (kind !== "expense" && kind !== "goal")) return false;
        if (scope.groupId != null && groupId !== scope.groupId) return false;
        return scope.categoryId == null || id === scope.categoryId;
    });
    const rows = categories.map((category) => {
        const { id, groupId } = category;
        const at = (index: number) =>
            range.get(index < 0 ? year - 1 : year)?.byCategory.get(id)?.[(index + 12) % 12];
        const current = at(month - 1);
        const assigned = BigInt(current?.budgeted ?? 0);
        const cover = Number(assigned - BigInt(Math.min(0, current?.balance ?? 0)));
        let target = Number(assigned);
        if (groups.get(groupId) === "goal" && (category.goalTarget ?? 0) > 0) {
            const progress = goalProgress(category, snapshot.budgets, year, month);
            if (progress.funded < progress.target) {
                target = Number(assigned + BigInt(progress.target) - BigInt(progress.funded));
            }
        }
        return {
            category,
            current,
            cover,
            target,
            history: [at(month - 2), at(month - 3), at(month - 4)],
        };
    });
    const availableNow = range.get(year)?.available[month - 1];
    const limit = BigInt(Number.MAX_SAFE_INTEGER);
    function plan(value: (row: (typeof rows)[number]) => number | undefined) {
        if (availableNow == null) return unavailablePlan("Missing budget history");
        const cells: BudgetCell[] = [];
        let available = BigInt(availableNow);
        for (const row of rows) {
            const amount = value(row);
            if (amount == null || !row.current) return unavailablePlan("Missing budget history");
            if (!Number.isSafeInteger(amount)) return unavailablePlan("Amount out of range");
            if (amount === row.current.budgeted) continue;
            available += BigInt(row.current.budgeted) - BigInt(amount);
            cells.push({ categoryId: row.category.id, year, month, amount });
        }
        if (available > limit || available < -limit) return unavailablePlan("Amount out of range");
        return { cells, available: Number(available), unavailable: "" };
    }
    return {
        last: plan((row) => row.history[0]?.budgeted),
        assigned: plan((row) => average(row.history, "budgeted")),
        spent: plan((row) => average(row.history, "outflows")),
        cover: plan((row) => row.cover),
        target: plan((row) => row.target),
        underfunded: plan((row) => Math.max(row.cover, row.target)),
    };
}
