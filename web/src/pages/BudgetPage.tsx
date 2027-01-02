import { demoSession } from "../demo/session.js";
import { QuickBudget } from "./QuickBudget.js";
import { BudgetUnavailable } from "./BudgetUnavailable.jsx";
import { useBudgetEditor, useBudgetYear } from "./useBudgetEditor.js";
import { GoalUrgency, DistributeGoalDialog } from "./BudgetGoals.js";
import { useMemo, type CSSProperties } from "react";
import { ActionIcon, Button, SegmentedControl } from "@mantine/core";
import InlineSelect from "../ui/InlineSelect.jsx";
import RowMenu from "../ui/RowMenu.jsx";
import { ArrowRightToLine, Plus, ChevronDown, EllipsisVertical } from "@gravity-ui/icons";
import { MONTHS_SHORT, MONTHS, rub } from "../format.js";
import BudgetCell from "../components/BudgetCell.jsx";
import { Money, BalancePill } from "../components/Money.jsx";
import { CategoryEditDialog, CategoryDeleteDialog } from "../components/CategoryDialogs.jsx";
import YearEdges from "../components/YearEdges.jsx";
import YearGrid from "../components/YearGrid.jsx";
import { goalProgress } from "../engine/goals.js";
import GoalCategoryLabel from "../components/GoalCategoryLabel.jsx";
import "../components/yeargrid.css";
import "./budget.css";
import { computeRange, type BudgetYearResult } from "../engine/budget.js";
import { PendingReport } from "../engine/reportWorker.js";
import type { Snapshot } from "../types.js";

type GoalStyle = CSSProperties & { "--goal-progress"?: string };
interface BudgetPageProps {
    results: Map<number, BudgetYearResult>;
    firstYear: number;
    lastYear: number;
}
export default function BudgetPage(props: BudgetPageProps) {
    const { results, firstYear, lastYear } = props;
    const { snapshot, year, setYear } = useBudgetYear();
    const range = useMemo(() => {
        try {
            return results.has(year) && (year === firstYear || results.has(year - 1))
                ? results
                : computeRange(snapshot, firstYear, year);
        } catch (reason) {
            if (reason instanceof PendingReport) throw reason;
            return null;
        }
    }, [results, year, snapshot, firstYear]);
    const years = Array.from({ length: lastYear - firstYear + 1 }, (_, i) => firstYear + i);
    if (!range) return <BudgetUnavailable year={year} years={years} setYear={setYear} />;
    return (
        <BudgetContent
            snapshot={snapshot}
            range={range}
            years={years}
            year={year}
            setYear={setYear}
            lastYear={lastYear}
        />
    );
}

function BudgetContent({
    snapshot,
    range,
    years,
    year,
    setYear,
    lastYear,
}: {
    snapshot: Snapshot;
    range: Map<number, BudgetYearResult>;
    years: number[];
    year: number;
    setYear: (year: number) => void;
    lastYear: number;
}) {
    const editor = useBudgetEditor(snapshot, range, year, lastYear);
    const quick = { snapshot, range, editor };
    const {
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
    } = editor;
    const {
        dialog,
        setDialog,
        selectedBudgetCell,
        setSelectedBudgetCell,
        fillingForward,
        completeMonth,
        creatingYear,
        selectedCategory,
    } = editor;
    const { res, groups, catsByGroup, unusedCount, canCreateYear, hasUnused, txCountByCat } =
        editor;
    const { available, overspent, income, refunds, budgetedTotal } = editor;
    const { setBudgets, notify, saveBudget, catMenu, fillForward, createNextYear } = editor;
    function renderToolbar() {
        return (
            <div className="budget-toolbar">
                <h1 className="page-title" style={{ margin: 0 }}>
                    Budget
                </h1>
                <InlineSelect
                    value={String(year)}
                    onChange={(v) => setYear(+v)}
                    data={years.map((y) => String(y))}
                />
                <Button
                    className={`budget-toolbar__create ${canCreateYear ? "" : "budget-toolbar__action_hidden"}`}
                    size="xs"
                    variant="light"
                    loading={creatingYear}
                    onClick={() => void createNextYear()}
                    disabled={!canCreateYear || demoSession()?.writable === false}
                    aria-hidden={!canCreateYear}
                    tabIndex={canCreateYear ? 0 : -1}
                >
                    Create {year}
                </Button>
                {mode === "month" && (
                    <div className="toolbar-scroll">
                        <SegmentedControl
                            value={String(month)}
                            onChange={(v) => setMonth(+v)}
                            data={MONTHS_SHORT.map((m, i) => ({ value: String(i), label: m }))}
                        />
                    </div>
                )}
                <div className="budget-toolbar__fill">
                    {selectedBudgetCell && selectedCategory && selectedBudgetCell.month < 12 && (
                        <Button
                            size="xs"
                            variant="light"
                            aria-label={`Fill ${selectedCategory.name} to Dec`}
                            loading={fillingForward}
                            onClick={() => void fillForward()}
                            title={`Replace ${selectedCategory.name}'s remaining ${selectedBudgetCell.year} budgets with this value`}
                        >
                            <span className="budget-toolbar__fill-label">
                                Fill {selectedCategory.name} to Dec
                            </span>
                            <ArrowRightToLine aria-hidden="true" width={16} height={16} />
                        </Button>
                    )}
                </div>
                <Button
                    className={`budget-toolbar__unused ${hasUnused ? "" : "budget-toolbar__action_hidden"}`}
                    size="xs"
                    variant="subtle"
                    onClick={() => setShowUnused((v) => !v)}
                    title="Categories with nothing budgeted, spent or held this year"
                    disabled={!hasUnused}
                    aria-hidden={!hasUnused}
                    tabIndex={hasUnused ? 0 : -1}
                >
                    {showUnused ? "Hide unused" : `Show ${unusedCount} unused`}
                </Button>
                <SegmentedControl
                    className="budget-toolbar__mode"
                    value={mode}
                    onChange={setMode}
                    data={[
                        { value: "month", label: "Month" },
                        { value: "year", label: "Year" },
                    ]}
                />
            </div>
        );
    }
    function renderEditors() {
        return (
            <>
                {dialog?.type === "delete" && (
                    <CategoryDeleteDialog
                        category={dialog.category}
                        categories={snapshot.categories}
                        txCount={txCountByCat.get(dialog.category.id) ?? 0}
                        onClose={() => setDialog(null)}
                    />
                )}
                {dialog?.type === "distribute" && (
                    <DistributeGoalDialog
                        goal={dialog.category}
                        budgets={snapshot.budgets}
                        startYear={year}
                        startMonth={mode === "month" ? month + 1 : now.getMonth() + 1}
                        setBudgets={setBudgets}
                        notify={notify}
                        onClose={() => setDialog(null)}
                    />
                )}
            </>
        );
    }
    function renderAnnual() {
        return (
            mode === "year" && (
                <YearEdges year={year} years={years} setYear={setYear}>
                    <YearGrid
                        res={res}
                        prevRes={range.get(year - 1) ?? null}
                        groups={groups}
                        catsByGroup={catsByGroup}
                        year={year}
                        currentMonth={year === now.getFullYear() ? now.getMonth() : -1}
                        completeMonth={completeMonth}
                        collapsed={collapsed}
                        setCollapsed={setCollapsed}
                        setBudget={saveBudget}
                        onSelectBudget={setSelectedBudgetCell}
                        onAddCategory={(groupId) =>
                            setDialog({ type: "edit", category: { groupId } })
                        }
                        onCategoryMenu={catMenu}
                        goalProgressFor={(c) =>
                            groups.find((g) => g.id === c.groupId)?.kind === "goal"
                                ? goalProgress(c, snapshot.budgets, todayYear, todayMonth)
                                : null
                        }
                    />
                </YearEdges>
            )
        );
    }
    return (
        <div className="fade-in">
            {renderToolbar()}

            {mode === "month" && (
                <>
                    <div className="budget-hero">
                        <div
                            className={`card hero-card hero-card_available ${completeMonth === month ? "hero-card_complete" : ""}`}
                        >
                            <div className="hero-card__label">Available to budget</div>
                            <div
                                className="hero-card__value num"
                                style={{
                                    color: available < 0 ? "var(--m-expense)" : "var(--m-income)",
                                }}
                            >
                                {rub(available)} ₽
                            </div>
                            <div className="hero-card__hint">
                                end of {MONTHS[month]}
                                {refunds > 0 && ` · includes ${rub(refunds)} ₽ in refunds`}
                            </div>
                        </div>
                        <div className="card hero-card">
                            <div className="hero-card__label">Income</div>
                            <div className="hero-card__value num">{rub(income)} ₽</div>
                            <div className="hero-card__hint">
                                {MONTHS[month]} {year}
                            </div>
                        </div>
                        <div className="card hero-card">
                            <div className="hero-card__label">Budgeted</div>
                            <div className="hero-card__value num">{rub(budgetedTotal)} ₽</div>
                            <div className="hero-card__hint">across all categories</div>
                        </div>
                        <div className="card hero-card">
                            <div className="hero-card__label">Overspent</div>
                            <div
                                className="hero-card__value num"
                                style={{
                                    color:
                                        overspent < 0 ? "var(--m-expense)" : "var(--m-text-faint)",
                                }}
                            >
                                {rub(overspent)} ₽
                            </div>
                            <div className="hero-card__hint">uncovered this month</div>
                        </div>
                    </div>

                    <div className="card budget-month-card">
                        <table className="budget-grid ledger-grid">
                            <thead>
                                <tr>
                                    <th>
                                        Category <QuickBudget {...quick} />
                                    </th>
                                    <th>Budgeted</th>
                                    <th>Activity</th>
                                    <th>Balance</th>
                                    <th style={{ width: 36 }} />
                                </tr>
                            </thead>
                            <tbody>
                                {groups.map((g) => {
                                    const cats = catsByGroup.get(g.id) ?? [];
                                    const isCollapsed = collapsed[g.id];
                                    let gb = 0,
                                        go = 0,
                                        gbal = 0;
                                    for (const c of cats) {
                                        const m = res.byCategory.get(c.id)?.[month];
                                        if (!m) continue;
                                        gb += m.budgeted;
                                        go += m.outflows;
                                        if (m.balance > 0) gbal += m.balance;
                                    }
                                    return [
                                        <tr
                                            key={`g${g.id}`}
                                            className="group-row"
                                            onClick={() =>
                                                setCollapsed({
                                                    ...collapsed,
                                                    [g.id]: isCollapsed !== true,
                                                })
                                            }
                                        >
                                            <td>
                                                <span
                                                    className={`group-row__chevron ${isCollapsed === true ? "group-row__chevron_collapsed" : ""}`}
                                                >
                                                    <ChevronDown width={14} height={14} />
                                                </span>
                                                {g.name}
                                                {g.kind === "goal" && (
                                                    <span className="goal-group-badge">Goals</span>
                                                )}
                                                <span className="group-row__count">
                                                    {cats.length}
                                                </span>
                                                <ActionIcon
                                                    size={20}
                                                    variant="subtle"
                                                    style={{ marginLeft: 8 }}
                                                    aria-label="Add category"
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        setDialog({
                                                            type: "edit",
                                                            category: { groupId: g.id },
                                                        });
                                                    }}
                                                >
                                                    <Plus width={12} height={12} />
                                                </ActionIcon>
                                            </td>
                                            <td className="budget-quick-group">
                                                <QuickBudget {...quick} scope={g} />
                                                <Money value={gb} />
                                            </td>
                                            <td>
                                                <Money value={go} signColor />
                                            </td>
                                            <td>
                                                <Money value={gbal} />
                                            </td>
                                            <td />
                                        </tr>,
                                        isCollapsed !== true &&
                                            cats.map((c) => {
                                                const m = res.byCategory.get(c.id)?.[month] ?? {
                                                    budgeted: 0,
                                                    outflows: 0,
                                                    balance: 0,
                                                };
                                                const progress =
                                                    g.kind === "goal"
                                                        ? goalProgress(
                                                              c,
                                                              snapshot.budgets,
                                                              todayYear,
                                                              todayMonth,
                                                          )
                                                        : null;
                                                const spentRatio =
                                                    m.budgeted > 0
                                                        ? Math.min(1, -m.outflows / m.budgeted)
                                                        : m.outflows < 0
                                                          ? 1
                                                          : 0;
                                                return (
                                                    <tr key={c.id} className="cat-row">
                                                        <td
                                                            className={
                                                                progress
                                                                    ? "goal-category-cell"
                                                                    : undefined
                                                            }
                                                            style={
                                                                progress
                                                                    ? ({
                                                                          "--goal-progress": `${progress.percent}%`,
                                                                      } as GoalStyle)
                                                                    : undefined
                                                            }
                                                        >
                                                            <span className="cat-row__name">
                                                                <GoalCategoryLabel
                                                                    name={c.name}
                                                                    progress={progress}
                                                                    urgency={
                                                                        progress ? (
                                                                            <GoalUrgency
                                                                                goal={c}
                                                                                funded={
                                                                                    progress.funded
                                                                                }
                                                                            />
                                                                        ) : null
                                                                    }
                                                                />
                                                                {!progress && (
                                                                    <span className="cat-progress">
                                                                        <span
                                                                            className="cat-progress__fill"
                                                                            style={{
                                                                                width: `${spentRatio * 100}%`,
                                                                                background:
                                                                                    m.balance < 0
                                                                                        ? "var(--m-expense)"
                                                                                        : "var(--m-accent)",
                                                                            }}
                                                                        />
                                                                    </span>
                                                                )}
                                                            </span>
                                                        </td>
                                                        <td className="budget-editable">
                                                            <BudgetCell
                                                                value={m.budgeted}
                                                                onSelect={() =>
                                                                    setSelectedBudgetCell({
                                                                        categoryId: c.id,
                                                                        year,
                                                                        month: month + 1,
                                                                    })
                                                                }
                                                                onChange={(v) =>
                                                                    saveBudget(
                                                                        c.id,
                                                                        year,
                                                                        month + 1,
                                                                        v,
                                                                    )
                                                                }
                                                            />
                                                            <QuickBudget {...quick} scope={c} />
                                                        </td>
                                                        <td>
                                                            <Money value={m.outflows} signColor />
                                                        </td>
                                                        <td>
                                                            <BalancePill value={m.balance} />
                                                        </td>
                                                        <td>
                                                            <span
                                                                className="cat-row__menu"
                                                                onClick={(e) => e.stopPropagation()}
                                                            >
                                                                <RowMenu
                                                                    size="xs"
                                                                    icon={
                                                                        <EllipsisVertical
                                                                            width={14}
                                                                            height={14}
                                                                        />
                                                                    }
                                                                    items={catMenu(c)}
                                                                />
                                                            </span>
                                                        </td>
                                                    </tr>
                                                );
                                            }),
                                    ];
                                })}
                            </tbody>
                        </table>
                    </div>
                </>
            )}

            {renderAnnual()}

            {dialog?.type === "edit" && (
                <CategoryEditDialog
                    category={dialog.category}
                    groups={groups}
                    onClose={() => setDialog(null)}
                />
            )}
            {renderEditors()}
        </div>
    );
}
