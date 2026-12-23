import { useEffect, useMemo, useState } from "react";
import { orderedGroups, categoriesByGroup } from "../categoryOrder.js";
import { reportBudget } from "../loadTrace.js";
import type { BudgetView, Snapshot } from "../types.js";
import YearGrid from "./YearGrid.js";

const noEdit = () => {};
const noMenu = () => [];

export default function BudgetBootstrap({
    snapshot,
    initial,
}: {
    snapshot: Snapshot;
    initial: NonNullable<BudgetView["initial"]>;
}) {
    useEffect(reportBudget, []);
    const [collapsed, setCollapsed] = useState<Record<number, boolean>>({});
    const groups = useMemo(
        () => [
            ...orderedGroups(snapshot.groups).filter((g) => g.kind === "expense"),
            ...orderedGroups(snapshot.groups).filter((g) => g.kind === "goal"),
        ],
        [snapshot.groups],
    );
    const categories = useMemo(
        () =>
            categoriesByGroup(
                snapshot.categories.filter((c) => !c.archived),
                groups,
            ),
        [snapshot.categories, groups],
    );
    return (
        <>
            <div className="budget-toolbar">
                <h1 className="page-title">Budget · {initial.year}</h1>
                <span role="status">Preparing editing and goals…</span>
            </div>
            <YearGrid
                readOnly
                res={initial.results.get(initial.year)!}
                prevRes={initial.results.get(initial.year - 1) ?? null}
                groups={groups}
                catsByGroup={categories}
                year={initial.year}
                currentMonth={new Date().getMonth()}
                collapsed={collapsed}
                setCollapsed={setCollapsed}
                setBudget={noEdit}
                onCategoryMenu={noMenu}
                onAddCategory={noEdit}
            />
        </>
    );
}
