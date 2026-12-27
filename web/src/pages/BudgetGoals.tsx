import { useState } from "react";
import AppDialog from "../ui/AppDialog.jsx";
import { FTextInput } from "../ui/fields.jsx";
import { goalSchedule, suggestedHorizon } from "../engine/goals.js";
import type { BudgetCell as BudgetCellModel, Category, ToastMessage } from "../types.js";
export function GoalUrgency({ goal, funded }: { goal: Category; funded: number }) {
    if (
        goal.goalTargetDate == null ||
        goal.goalTargetDate === "" ||
        funded >= (goal.goalTarget ?? 0)
    )
        return null;
    const days = Math.ceil(
        (new Date(`${goal.goalTargetDate}T23:59:59`).getTime() - Date.now()) / 86_400_000,
    );
    if (days > 60) return null;
    const overdue = days < 0;
    return (
        <span className={`goal-urgency ${overdue ? "goal-urgency_overdue" : ""}`}>
            {overdue ? " · overdue" : ` · 🔥 ${days}d left`}
        </span>
    );
}

export function DistributeGoalDialog({
    goal,
    budgets,
    startYear,
    startMonth,
    setBudgets,
    notify,
    onClose,
}: {
    goal: Category;
    budgets: BudgetCellModel[];
    startYear: number;
    startMonth: number;
    setBudgets: (cells: BudgetCellModel[]) => Promise<void>;
    notify: (toast: ToastMessage) => void;
    onClose: () => void;
}) {
    const suggestedMonths = (() => {
        if (goal.goalTargetDate == null || goal.goalTargetDate === "") return "";
        if (!/^\d{4}-\d{2}-\d{2}$/.test(goal.goalTargetDate)) return "";
        return String(suggestedHorizon(startYear, startMonth, goal.goalTargetDate));
    })();
    const [months, setMonths] = useState(suggestedMonths);
    const [busy, setBusy] = useState(false);
    const count = Number.parseInt(months, 10);
    const apply = async () => {
        if (!(count > 0 && count <= 120 && (goal.goalTarget ?? 0) > 0)) return;
        setBusy(true);
        try {
            const cells = goalSchedule(goal, budgets, startYear, startMonth, count);
            await setBudgets(cells);
            onClose();
        } catch (e) {
            notify({ title: "Failed to distribute goal", content: String(e), theme: "danger" });
        } finally {
            setBusy(false);
        }
    };
    return (
        <AppDialog
            title={`Distribute ${goal.name}`}
            onClose={onClose}
            onApply={() => void apply()}
            applyText="Distribute"
            applyLoading={busy}
            applyDisabled={!(count > 0 && count <= 120 && (goal.goalTarget ?? 0) > 0)}
        >
            <div className="goal-distribute-prompt">Number of months</div>
            <FTextInput
                type="number"
                min={1}
                max={120}
                value={months}
                onChange={(e) => setMonths(e.target.value)}
                placeholder="For example, 6"
                autoFocus
            />
        </AppDialog>
    );
}
