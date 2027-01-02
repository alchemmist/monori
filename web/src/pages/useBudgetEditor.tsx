import { demoSession } from "../demo/session.js";
import { reportDate } from "../demo/reportDate.js";
import { reportBudget } from "../loadTrace.js";
import { useEffect, useMemo, useRef, useState } from "react";
import { currentSession, sessionStamp, useStore } from "../store.js";
import { SessionChangedError } from "../store/context.js";
import { orderedGroups, categoriesByGroup } from "../categoryOrder.js";
import { MONTHS, normalizeKop } from "../format.js";
import { goalProgress } from "../engine/goals.js";
import { categoryUsage } from "../engine/splits.js";
import { type BudgetYearResult } from "../engine/budget.js";
import type { BudgetCell as BudgetCellModel, Category, Id, Snapshot } from "../types.js";
import type { RowMenuItem } from "../ui/RowMenu.js";
type BudgetDialog =
    | { type: "edit"; category: Partial<Category> & Pick<Category, "groupId"> }
    | { type: "delete" | "distribute"; category: Category };
type SelectedBudgetCell = Omit<BudgetCellModel, "amount">;
export function useBudgetYear() {
    const snapshot = useStore((s) => s.snapshot);
    const [year, setYear] = useState(() => reportDate(snapshot?.demoAsOf).getFullYear());
    if (!snapshot) throw new Error("budget page requires a loaded snapshot");
    return { snapshot, year, setYear };
}

export function useBudgetEditor(
    snapshot: Snapshot,
    range: Map<number, BudgetYearResult>,
    year: number,
    lastYear: number,
) {
    useEffect(reportBudget, []);
    const setBudget = useStore((s) => s.setBudget);
    const setBudgets = useStore((s) => s.setBudgets);
    const copyBudgetYear = useStore((s) => s.copyBudgetYear);
    const fillBudgetForward = useStore((s) => s.fillBudgetForward);
    const archiveGoal = useStore((s) => s.archiveGoal);
    const patchCategory = useStore((s) => s.patchCategory);
    const notify = useStore((s) => s.notify);
    const now = reportDate(snapshot.demoAsOf);
    const todayYear = now.getFullYear();
    const todayMonth = now.getMonth() + 1;
    const [month, setMonth] = useState(now.getMonth()); // 0-based
    const [mode, setMode] = useState<"year" | "month">("year");
    const [collapsed, setCollapsed] = useState<Record<number, boolean>>({});
    const [showUnused, setShowUnused] = useState(false);
    const [dialog, setDialog] = useState<BudgetDialog | null>(null);
    const [selectedBudgetCell, setSelectedBudgetCell] = useState<SelectedBudgetCell | null>(null);
    const [savingQuickBudget, setSavingQuickBudget] = useState(false);
    const [fillingForward, setFillingForward] = useState(false);
    // 0-based index of the month whose Available just hit zero, or -1. The
    // celebration is transient: it plays and then clears itself after the sweep.
    const [completeMonth, setCompleteMonth] = useState(-1);
    const celebrateTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
    const [creatingYear, setCreatingYear] = useState(false);

    const res = range.get(year);
    if (!res) throw new Error(`budget result for ${year} is missing`);
    const groups = useMemo(
        () => [
            ...orderedGroups(snapshot.groups).filter((g) => g.kind === "expense"),
            ...orderedGroups(snapshot.groups).filter((g) => g.kind === "goal"),
        ],
        [snapshot.groups],
    );
    const allCatsByGroup = useMemo(
        () => categoriesByGroup(snapshot.categories, groups),
        [snapshot.categories, groups],
    );

    // a category the selected year never touched — nothing budgeted, nothing
    // spent, no balance sitting in the envelope — is noise in every view; a
    // carried balance keeps it visible, since hiding money would be worse
    const { catsByGroup, unusedCount } = useMemo(() => {
        const used = (c: Category) =>
            (res.byCategory.get(c.id) ?? []).some(
                (m) =>
                    normalizeKop(m.budgeted) !== 0 ||
                    normalizeKop(m.outflows) !== 0 ||
                    normalizeKop(m.balance) !== 0,
            );
        let unused = 0;
        const filtered = new Map<Id, Category[]>();
        const kinds = new Map(groups.map((g) => [g.id, g.kind]));
        for (const [gid, cats] of allCatsByGroup) {
            if (kinds.get(gid) === "goal") {
                const current = cats.filter(
                    (c) =>
                        goalProgress(c, snapshot.budgets, todayYear, todayMonth).status ===
                        "active",
                );
                unused += cats.length - current.length;
                filtered.set(gid, showUnused ? cats : current);
                continue;
            }
            const active = cats.filter((c) => {
                if (c.archived) return false;
                return used(c);
            });
            unused += cats.length - active.length;
            filtered.set(gid, showUnused ? cats.filter((c) => !c.archived) : active);
        }
        return { catsByGroup: filtered, unusedCount: unused };
    }, [allCatsByGroup, groups, res, showUnused, snapshot.budgets, todayMonth, todayYear]);
    const canCreateYear = year === lastYear && year > 2000 && year <= 2100;
    const hasUnused = unusedCount > 0;

    const txCountByCat = useMemo(() => categoryUsage(snapshot), [snapshot]);

    const available = res.available[month]!;
    const overspent = res.overspent[month]!;
    const income = res.income[month]!;
    const refunds = res.refunds[month]!;
    const budgetedTotal = res.budgetedTotal[month]!;

    // any navigation cancels an in-flight celebration
    useEffect(() => {
        if (celebrateTimer.current) clearTimeout(celebrateTimer.current);
        setCompleteMonth(-1);
    }, [year, month, mode]);

    useEffect(
        () => () => {
            if (celebrateTimer.current) clearTimeout(celebrateTimer.current);
        },
        [],
    );

    const saveBudget = (
        categoryId: Id,
        targetYear: number,
        targetMonth: number,
        amount: number,
    ) => {
        if (demoSession()?.writable === false) return;
        const target = range.get(targetYear);
        const previous = normalizeKop(
            target?.byCategory.get(categoryId)?.[targetMonth - 1]?.budgeted ?? 0,
        );
        const delta = amount - previous;
        // celebrate whichever month this edit drives to exactly zero — any month,
        // not only the current or the one on screen
        const before = normalizeKop(target?.available[targetMonth - 1] ?? 0);
        const after = normalizeKop(before - delta);
        const hitsZero = before !== 0 && after === 0;
        const write = setBudget(categoryId, targetYear, targetMonth, amount);
        if (targetYear === year && hitsZero) {
            setCompleteMonth(targetMonth - 1);
            if (celebrateTimer.current) clearTimeout(celebrateTimer.current);
            celebrateTimer.current = setTimeout(() => setCompleteMonth(-1), 1100);
        }
        return write;
    };

    const saveQuickBudget = async (
        edit: BudgetCellModel | BudgetCellModel[],
        targetMonth: number,
    ) => {
        const stamp = sessionStamp();
        setSavingQuickBudget(true);
        const bulk = Array.isArray(edit);
        try {
            if (bulk) await setBudgets(edit);
            else await saveBudget(edit.categoryId, edit.year, edit.month, edit.amount);
            if (!currentSession(stamp)) return;
            notify({
                title: "Budget updated",
                content: `${MONTHS[targetMonth - 1]} ${year} · ${bulk ? edit.length : 1} changed`,
                theme: "success",
            });
        } catch (error) {
            // setBudget already rolls back and reports single-cell failures for the active session.
            if (bulk && !(error instanceof SessionChangedError) && currentSession(stamp))
                notify({
                    title: "Failed to update budget",
                    content: String(error),
                    theme: "danger",
                });
        } finally {
            setSavingQuickBudget(false);
        }
    };

    const catMenu = (c: Category): RowMenuItem[] => {
        const goal = groups.find((g) => g.id === c.groupId)?.kind === "goal";
        const toggleGoal = async () => {
            try {
                if (c.archived) {
                    await patchCategory(c.id, { archived: false, goalStatus: "active" });
                } else {
                    await archiveGoal(c.id);
                }
            } catch (e) {
                notify({ title: "Failed to update goal", content: String(e), theme: "danger" });
            }
        };
        return [
            { action: () => setDialog({ type: "edit", category: c }), text: "Edit" },
            ...(goal
                ? [
                      {
                          action: () =>
                              setDialog({
                                  type: (c.goalTarget ?? 0) > 0 ? "distribute" : "edit",
                                  category: c,
                              }),
                          text:
                              (c.goalTarget ?? 0) > 0
                                  ? "Distribute across months"
                                  : "Set target first",
                      },
                      {
                          action: toggleGoal,
                          text: c.archived ? "Open goal" : "Close goal",
                      },
                  ]
                : []),
            {
                action: () => setDialog({ type: "delete", category: c }),
                text: "Delete",
                theme: "danger",
            },
        ];
    };

    const selectedCategory = selectedBudgetCell
        ? snapshot.categories.find((c) => c.id === selectedBudgetCell.categoryId)
        : null;
    const canFillForward = Boolean(
        selectedBudgetCell && selectedBudgetCell.month < 12 && selectedCategory,
    );

    const fillForward = async () => {
        if (!canFillForward || !selectedBudgetCell || !selectedCategory) return;
        setFillingForward(true);
        try {
            const count = await fillBudgetForward(
                selectedBudgetCell.categoryId,
                selectedBudgetCell.year,
                selectedBudgetCell.month,
            );
            notify({
                title: "Budget filled through December",
                content: `${selectedCategory.name}: ${count} month${count === 1 ? "" : "s"}`,
                theme: "success",
            });
        } catch (e) {
            notify({ title: "Failed to fill budget", content: String(e), theme: "danger" });
        } finally {
            setFillingForward(false);
        }
    };

    const createNextYear = async () => {
        const sourceYear = year - 1;
        setCreatingYear(true);
        try {
            const count = await copyBudgetYear(sourceYear, year);
            notify({
                title: `${year} budget created`,
                content: `${count} budget cell${count === 1 ? "" : "s"} copied from ${sourceYear}`,
                theme: "success",
            });
        } catch (e) {
            notify({ title: "Failed to create budget year", content: String(e), theme: "danger" });
        } finally {
            setCreatingYear(false);
        }
    };

    return {
        setBudgets,
        notify,
        now,
        todayYear,
        todayMonth,
        month,
        setMonth,
        mode,
        setMode,
        collapsed,
        setCollapsed,
        showUnused,
        setShowUnused,
        dialog,
        setDialog,
        selectedBudgetCell,
        setSelectedBudgetCell,
        fillingForward,
        completeMonth,
        creatingYear,
        res,
        groups,
        catsByGroup,
        unusedCount,
        canCreateYear,
        hasUnused,
        txCountByCat,
        available,
        overspent,
        income,
        refunds,
        budgetedTotal,
        saveBudget: (...args: Parameters<typeof saveBudget>) => void saveBudget(...args),
        savingQuickBudget,
        saveQuickBudget,
        catMenu,
        selectedCategory,
        fillForward,
        createNextYear,
    };
}
