import { expect, it, vi } from "vitest";
import { renderUI, screen, buildSnapshot } from "../test/render.js";
import { computeRange } from "../engine/budget.js";
import * as trace from "../loadTrace.js";
import BudgetBootstrap from "./BudgetBootstrap.js";

it("shows zero carry when the initial year is the opening year", () => {
    const snapshot = buildSnapshot({ transactions: [], budgets: [] });
    const results = computeRange(snapshot, 2026, 2026);
    const { container } = renderUI(
        <BudgetBootstrap snapshot={snapshot} initial={{ year: 2026, results }} />,
    );
    expect(container.querySelector(".yg-msum__break .yg-break__val")?.textContent).toBe("0");
});

it("shows expense and goal rows in order, hides archived and income rows, and retains January carry", async () => {
    const snapshot = buildSnapshot({
        accounts: [{ id: 1, openingBalance: 100000, openingDate: "2025-01-01" }],
        groups: [
            { id: 3, name: "Income", kind: "income" },
            { id: 2, name: "Goals", kind: "goal" },
            { id: 1, name: "Living", kind: "expense" },
        ],
        categories: [
            { id: 1, groupId: 1, name: "Food" },
            { id: 2, groupId: 2, name: "Trip", goalTarget: 10000 },
            { id: 3, groupId: 1, name: "Archived", archived: true },
            { id: 4, groupId: 3, name: "Salary" },
        ],
        budgets: [{ categoryId: 1, year: 2025, month: 12, amount: 5000 }],
        transactions: [],
    });
    const results = computeRange(snapshot, 2025, 2026);
    const paint = vi.spyOn(trace, "reportBudget");
    const { container, user } = renderUI(
        <BudgetBootstrap snapshot={snapshot} initial={{ year: 2026, results }} />,
    );
    expect(paint).toHaveBeenCalledOnce();
    expect(
        [...container.querySelectorAll(".yg-group-label")].map((node) => node.textContent),
    ).toEqual(["Living", "Goals"]);
    expect(screen.getByText("Food")).toBeVisible();
    expect(screen.getByText("Trip")).toBeVisible();
    expect(screen.queryByText("Archived")).toBeNull();
    expect(screen.queryByText("Salary")).toBeNull();
    expect(container.querySelector(".yg-msum__break .yg-break__val")?.textContent).toBe("950");
    expect(container.querySelector(".yg-row-menu button")).toBeNull();
    expect(container.querySelector(".budget-cell[role=button]")).toBeNull();
    for (const add of screen.getAllByRole("button", { name: "Add category" }))
        expect(add).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Living" }));
    expect(screen.queryByText("Food")).toBeNull();
    expect(screen.getByText("Trip")).toBeVisible();
});
