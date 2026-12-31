import { useState } from "react";
import { ActionIcon, Button, Menu, Text } from "@mantine/core";
import { Thunderbolt } from "@gravity-ui/icons";
import { demoSession } from "../demo/session.js";
import { exactAmountInput, MONTHS } from "../format.js";
import { quickBudget } from "../engine/quickBudget.js";
import type { BudgetYearResult } from "../engine/budget.js";
import type { Category, CategoryGroup, Snapshot } from "../types.js";
import type { useBudgetEditor } from "./useBudgetEditor.js";

type Plan = ReturnType<typeof quickBudget>["last"];

function preview({ cells, available, unavailable }: Plan, single: boolean) {
    if (unavailable !== "") return unavailable;
    const first = cells[0];
    if (!first) return "No change";
    const cleared = cells.filter((cell) => cell.amount === 0).length;
    const { amount } = first;
    const changes = single
        ? amount === 0
            ? "Clear budget"
            : `Replace with ${exactAmountInput(amount)} ₽`
        : [
              cells.length > cleared ? `Replace ${cells.length - cleared}` : "",
              cleared > 0 ? `clear ${cleared}` : "",
          ]
              .filter(Boolean)
              .join(", ");
    return `${changes} · ${exactAmountInput(available) || "0"} ₽ available`;
}

function budgetScope(scope?: Category | CategoryGroup) {
    if (!scope) return { category: null, filter: {} };
    if ("groupId" in scope) return { category: scope, filter: { categoryId: scope.id } };
    return { category: null, filter: { groupId: scope.id } };
}

export function QuickBudget({
    snapshot,
    range,
    editor,
    scope,
}: {
    snapshot: Snapshot;
    range: Map<number, BudgetYearResult>;
    editor: ReturnType<typeof useBudgetEditor>;
    scope?: Category | CategoryGroup;
}) {
    const [opened, setOpened] = useState(false);
    const { category, filter } = budgetScope(scope);
    if (demoSession()?.writable === false || category?.archived === true) return null;
    const {
        res: { year },
        savingQuickBudget: busy,
    } = editor;
    const month = editor.month + 1;
    const name = scope?.name ?? `${MONTHS[month - 1]} ${year}`;
    const plans = opened ? quickBudget(snapshot, range, year, month, filter) : null;
    const label = `Quick budget for ${name}`;
    const icon = <Thunderbolt aria-hidden="true" width={15} height={15} />;
    function item(title: string, plan: Plan) {
        const first = plan.cells[0];
        const disabled = busy || plan.unavailable !== "" || !first;
        return (
            <Menu.Item
                disabled={disabled}
                onClick={
                    disabled
                        ? undefined
                        : () => void editor.saveQuickBudget(category ? first : plan.cells)
                }
            >
                {title}
                <Text component="span" display="block" size="xs">
                    {preview(plan, category !== null)}
                </Text>
            </Menu.Item>
        );
    }
    return (
        <span
            className={!scope ? "quick-budget-month" : "quick-budget-cell"}
            onClick={(event) => event.stopPropagation()}
        >
            <Menu
                opened={opened}
                onChange={setOpened}
                position="bottom-start"
                width={290}
                middlewares={{ flip: { fallbackStrategy: "bestFit" }, size: { padding: 8 } }}
            >
                <Menu.Target>
                    {!scope ? (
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
                <Menu.Dropdown style={{ overflowY: "auto" }}>
                    {plans && (
                        <>
                            <Menu.Label>
                                {name}
                                {!category && " · includes hidden categories"}
                            </Menu.Label>
                            {item("Budget like last month", plans.last)}
                            {item("Average budgeted (3 months)", plans.assigned)}
                            {item("Average spent (3 months)", plans.spent)}
                            <Menu.Divider />
                            {item("Cover overspending", plans.cover)}
                            {item("Set to target", plans.target)}
                            {!scope &&
                                item("Cover overspending and fund targets", plans.underfunded)}
                        </>
                    )}
                </Menu.Dropdown>
            </Menu>
        </span>
    );
}
