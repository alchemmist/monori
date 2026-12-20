import { z } from "zod";
import type { BudgetCell, Category, Snapshot } from "../types.js";
import { number, period, project, previewAssignments, utility } from "./kernel.js";
type GoalCategory = {
    id: Category["id"];
    goalTarget?: Category["goalTarget"] | undefined;
    archived?: Category["archived"];
};
function goalBook(goal: GoalCategory, budgets: BudgetCell[]) {
    const snapshot: Snapshot = {
        accounts: [],
        transactions: [],
        transfers: [],
        budgets: budgets.filter((b) => b.categoryId === goal.id),
        groups: [{ id: 1, name: "", kind: "goal" }],
        categories: [
            {
                id: goal.id,
                groupId: 1,
                goalTarget: goal.goalTarget ?? 0,
                archived: goal.archived ?? false,
                name: "",
                keywords: "",
                sort: 0,
            },
        ],
    };
    return snapshot;
}
export function suggestedHorizon(year: number, month: number, deadline: string) {
    return utility(z.number().int(), { horizon: { start: period(year, month), deadline } });
}
export function goalSchedule(
    goal: GoalCategory,
    budgets: BudgetCell[],
    year: number,
    month: number,
    months: number,
) {
    const snapshot = goalBook(goal, budgets);
    const start = period(year, month);
    const assignments = previewAssignments(snapshot, start, [
        { distribute: { category: String(goal.id), start, months } },
    ]);
    const planned = new Map(
        assignments.filter((a) => a.period >= start).map((a) => [a.period, number(a.amount)]),
    );
    // MFK orders assignments by period. Require an end before clearing trailing cells.
    const end = z.string().parse([...planned.keys()].at(-1));
    for (const cell of snapshot.budgets) {
        const key = period(cell.year, cell.month);
        if (key > end) planned.set(key, 0);
    }
    return [...planned].map(([key, amount]) => ({
        categoryId: goal.id,
        year: +key.slice(0, 4),
        month: +key.slice(5),
        amount,
    }));
}
export function goalProgress(
    goal: GoalCategory,
    budgets: BudgetCell[],
    year: number,
    month: number,
) {
    const from = period(year, month);
    const snapshot = goalBook(goal, budgets);
    const progress = project(snapshot, { from }).budget.months[from]!.categories[goal.id]!.goal!;
    return {
        funded: number(progress.funded),
        target: number(progress.target),
        percent: progress.percent,
        status: progress.status,
    };
}
