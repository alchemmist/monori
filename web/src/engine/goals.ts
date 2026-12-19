import type { BudgetCell, Category, Snapshot } from "../types.js";
import { number, period, project } from "./kernel.js";
type GoalCategory = {
    id: Category["id"];
    goalTarget?: Category["goalTarget"] | undefined;
    archived?: Category["archived"];
};
export function goalProgress(
    goal: GoalCategory,
    budgets: BudgetCell[],
    year: number,
    month: number,
) {
    const from = period(year, month);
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
    const progress = project(snapshot, { from }).budget.months[from]!.categories[goal.id]!.goal!;
    return {
        funded: number(progress.funded),
        target: number(progress.target),
        percent: progress.percent,
        status: progress.status,
    };
}
