import { useMemo } from "react";
import { ActionIcon, Button, Menu, Text } from "@mantine/core";
import { Thunderbolt } from "@gravity-ui/icons";
import { demoSession } from "../demo/session.js";
import { exactAmountInput, MONTHS } from "../format.js";
import { quickBudget } from "../engine/quickBudget.js";
import type { BudgetYearResult } from "../engine/budget.js";
import type { Category, CategoryGroup, Snapshot } from "../types.js";
import type { useBudgetEditor } from "./useBudgetEditor.js";

type MonthPlans = ReturnType<typeof quickBudget>;
const actions = [
    ["last", "Budget like last month"],
    ["assigned", "Average budgeted (3 months)"],
    ["spent", "Average spent (3 months)"],
    ["cover", "Cover overspending"],
    ["target", "Set to target"],
    ["underfunded", "Cover overspending and fund targets"],
] as const;

function preview({ cells, available }: MonthPlans["last"], amount: number | null) {
    const cleared = cells.filter((cell) => cell.amount === 0).length;
    const changes =
        amount !== null
            ? amount === 0
                ? "Clear budget"
                : `Replace with ${exactAmountInput(amount)} ₽`
            : [
                  cells.length > cleared ? `Replace ${cells.length - cleared}` : "",
                  cleared > 0 ? `clear ${cleared}` : "",
              ]
                  .filter(Boolean)
                  .join(", ");
    const balance = exactAmountInput(available).replace("-", "−") || "0";
    return `${changes} · Available: ${balance} ₽`;
}

function scopePlans(data: MonthPlans, scope?: Category | CategoryGroup) {
    if (!scope) return { plans: data, category: false };
    if ("groupId" in scope) return { plans: data.byCategory.get(scope.id), category: true };
    return { plans: data.group(scope.id), category: false };
}

export function useQuickBudget(
    snapshot: Snapshot,
    range: Map<number, BudgetYearResult>,
    editor: ReturnType<typeof useBudgetEditor>,
) {
    const {
        res: { year },
        savingQuickBudget: busy,
    } = editor;
    const selected = editor.mode === "month" ? editor.month + 1 : 0;
    const writable = demoSession()?.writable !== false;
    const months = useMemo(
        () =>
            MONTHS.map((_, i) =>
                writable && (!selected || selected === i + 1)
                    ? quickBudget(snapshot, range, year, i + 1)
                    : null,
            ),
        [writable, snapshot, range, year, selected],
    );
    return function renderQuickBudget(month: number, scope?: Category | CategoryGroup) {
        const data = months[month - 1];
        if (!data) return null;
        const { plans, category } = scopePlans(data, scope);
        if (!plans) return null;
        const items = actions.flatMap(([key, title]) => {
            const plan = plans[key];
            const first = plan.cells[0];
            if (!first || (scope && key === "underfunded")) return [];
            return (
                <Menu.Item
                    key={key}
                    disabled={busy}
                    onClick={() =>
                        void editor.saveQuickBudget(category ? first : plan.cells, month)
                    }
                >
                    {title}
                    <Text component="span" display="block" size="xs">
                        {preview(plan, category ? first.amount : null)}
                    </Text>
                </Menu.Item>
            );
        });
        if (!items.length) return null;
        const period = `${MONTHS[month - 1]} ${year}`;
        const name = !scope ? period : selected ? scope.name : `${scope.name} · ${period}`;
        const label = `Quick budget for ${name}`;
        const icon = <Thunderbolt aria-hidden="true" width={15} height={15} />;
        const full = !scope && selected !== 0;
        return (
            <span
                className={full ? "quick-budget-month" : "quick-budget-cell"}
                onClick={(event) => event.stopPropagation()}
            >
                <Menu
                    key={period}
                    position="bottom-start"
                    width={290}
                    middlewares={{ flip: { fallbackStrategy: "bestFit" }, size: { padding: 8 } }}
                >
                    <Menu.Target>
                        {full ? (
                            <Button
                                aria-label={label}
                                leftSection={icon}
                                disabled={busy}
                                size="xs"
                                variant="light"
                            >
                                Quick budget
                            </Button>
                        ) : (
                            <ActionIcon
                                size={28}
                                variant="subtle"
                                disabled={busy}
                                aria-label={label}
                                title={label}
                            >
                                {icon}
                            </ActionIcon>
                        )}
                    </Menu.Target>
                    <Menu.Dropdown className="glass" style={{ overflowY: "auto" }}>
                        <Menu.Label>
                            {name}
                            {!category && " · includes hidden categories"}
                        </Menu.Label>
                        {items}
                    </Menu.Dropdown>
                </Menu>
            </span>
        );
    };
}
