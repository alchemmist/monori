import { describe, expect, it, vi } from "vitest";
import { renderUI, screen, within } from "../test/render.jsx";
import YearGrid from "./YearGrid.jsx";
import type { BudgetMonth } from "../engine/budget.js";

const year = 2026;
const emptyMonths = (): BudgetMonth[] =>
    Array.from({ length: 12 }, () => ({ budgeted: 0, outflows: 0, balance: 0 }));

function renderGrid({
    first,
    second,
    banner = false,
}: { first?: Partial<BudgetMonth>; second?: Partial<BudgetMonth>; banner?: boolean } = {}) {
    const groceries = emptyMonths();
    const rent = emptyMonths();
    Object.assign(
        groceries[0]!,
        first ?? { budgeted: 1_000_00, outflows: -500_00, balance: 500_00 },
    );
    Object.assign(rent[0]!, second ?? { budgeted: 200_00, outflows: -300_00, balance: -100_00 });
    const res = {
        year,
        available: Array.from({ length: 12 }, (): number => 0),
        refunds: Array.from({ length: 12 }, (): number => 0),
        cashDeficit: Array.from({ length: 12 }, (): number => 0),
        overspent: Array.from({ length: 12 }, (): number => 0),
        income: Array.from({ length: 12 }, (): number => 0),
        budgetedTotal: Array.from({ length: 12 }, (): number => 0),
        byCategory: new Map([
            [2, groceries],
            [3, rent],
        ]),
    };
    const props = {
        res,
        prevRes: null,
        groups: [{ id: 7, name: "Home", kind: "expense", sort: 0 }],
        catsByGroup: new Map([
            [
                7,
                [
                    {
                        id: 2,
                        groupId: 7,
                        name: "Groceries",
                        keywords: "",
                        archived: false,
                        sort: 0,
                    },
                    { id: 3, groupId: 7, name: "Rent", keywords: "", archived: false, sort: 1 },
                ],
            ],
        ]),
        year,
        currentMonth: 0,
        collapsed: {},
        setCollapsed: vi.fn(),
        setBudget: vi.fn(),
        onSelectBudget: vi.fn(),
        onCategoryMenu: () => [],
        onAddCategory: vi.fn(),
    };
    const grid = <YearGrid {...props} />;
    const ui = renderUI(
        banner ? (
            <div className="content">
                <div className="demo-banner">Demo</div>
                {grid}
            </div>
        ) : (
            grid
        ),
    );
    return { ...ui, props };
}

describe("YearGrid", () => {
    it("observes the demo banner and sums layout offsets on resize", () => {
        const observe = vi.spyOn(ResizeObserver.prototype, "observe");
        renderGrid({ banner: true });
        const grid = screen.getByRole("region", { name: "Year budget grid" });
        const content = grid.closest(".content")!;
        expect(observe).toHaveBeenCalledWith(screen.getByText("Demo"));
        Object.defineProperties(grid, {
            offsetTop: { value: 32 },
            offsetParent: { value: content },
        });
        Object.defineProperty(content, "offsetTop", { value: 48 });
        window.dispatchEvent(new Event("resize"));
        expect(grid.style.getPropertyValue("--yg-top")).toBe("80px");
    });

    it("distinguishes positive, negative and balanced availability", () => {
        const { props, rerender, container } = renderGrid();
        const available = [500, -500, 0, ...props.res.available.slice(3)];
        rerender(<YearGrid {...props} res={{ ...props.res, available }} />);
        const values = container.querySelectorAll(".yg-msum__av");
        expect(values[0]).toHaveClass("yg-num_pos");
        expect(values[1]).toHaveClass("yg-num_neg");
        expect(values[2]).toHaveClass("yg-num_zero");
    });

    it("marks only January as current and only category budgets as editable", () => {
        renderGrid();
        for (const name of ["Home", "Groceries"]) {
            const cells = [...screen.getByText(name).closest("tr")!.cells];
            expect(cells.filter((cell) => cell.classList.contains("yg-cell_now"))).toEqual(
                cells.slice(1, 4),
            );
            expect(cells.filter((cell) => cell.classList.contains("budget-editable"))).toEqual(
                name === "Home"
                    ? []
                    : Array.from({ length: 12 }, (_, month) => cells[1 + month * 3]),
            );
        }
    });

    it.each(["left", "right"])("keeps Total and Avg together on the %s", (side) => {
        localStorage.setItem("monori.budget.totalPosition", JSON.stringify(side));
        try {
            renderGrid();
            const labels = screen.getByText("Category").closest("tr")!.cells;
            const index = side === "left" ? 1 : labels.length - 2;
            expect(labels[index]).toHaveTextContent("Total");
            expect(labels[index + 1]).toHaveTextContent("Avg");
            const band = screen.getByRole("columnheader", { name: "Year totals" });
            expect(band).toHaveAttribute("colspan", "2");
            expect(band.nextElementSibling === null).toBe(side === "right");
            for (const name of ["Home", "Groceries"]) {
                const cells = screen.getByText(name).closest("tr")!.cells;
                expect(cells[index]).toHaveClass("yg-total", "yg-num_neg");
                expect(cells[index + 1]).toHaveClass("yg-total", "yg-num_dim");
                expect(cells[side === "left" ? 3 : 1]).toHaveClass("yg-cell_now");
            }
        } finally {
            localStorage.removeItem("monori.budget.totalPosition");
        }
    });

    it("exposes the grid and its totals header to assistive technology", () => {
        const observe = vi.spyOn(ResizeObserver.prototype, "observe");
        renderGrid();
        expect(observe).not.toHaveBeenCalledWith(undefined);

        const region = screen.getByRole("region", { name: "Year budget grid" });
        expect(region).toBeInTheDocument();
        const table = within(region).getByRole("table");
        expect(table.style.width).toBe("calc(var(--yg-name-width) + 3116px)");
        expect(within(region).getByRole("columnheader", { name: "Year totals" })).toHaveTextContent(
            "Total",
        );
    });

    it("shows group totals from all activity but only positive category balances", () => {
        renderGrid();

        const cells = [
            ...screen
                .getByText("Home")
                .closest<HTMLElement>("tr")!
                .querySelectorAll<HTMLElement>("td"),
        ].map((cell) => cell.textContent);
        expect(cells.slice(1, 4)).toEqual(["1 200", "-800", "500"]);
        expect(cells.slice(-2)).toEqual(["-800", "-67"]);
    });

    it("hides category rows on collapse without changing the group subtotal", async () => {
        const { user, props, rerender } = renderGrid();

        const toggle = screen.getByRole("button", { name: "Home", expanded: true });
        toggle.focus();
        await user.keyboard("{Enter}");

        expect(props.setCollapsed).toHaveBeenCalledWith({ 7: true });
        rerender(<YearGrid {...props} collapsed={{ 7: true }} />);
        expect(screen.getByRole("button", { name: "Home", expanded: false })).toBeInTheDocument();
        expect(screen.getByText("Home").closest<HTMLElement>("tr")!).toHaveTextContent("-800");
        expect(screen.queryByText("Groceries")).not.toBeInTheDocument();
    });

    it("sends a budget edit to the category and one-based month displayed in the cell", async () => {
        const { user, props } = renderGrid();
        const row = screen.getByText("Rent").closest<HTMLElement>("tr")!;
        const januaryBudget = within(row).getByRole("button", { name: "200" });

        await user.click(januaryBudget);
        const input = screen.getByRole("textbox");
        await user.clear(input);
        await user.type(input, "321");
        await user.keyboard("{Enter}");

        expect(props.setBudget).toHaveBeenCalledWith(3, year, 1, 321_00);
    });

    it("uses the latest edit handlers even when the month values are unchanged", async () => {
        const { user, props, rerender } = renderGrid();
        const setBudget = vi.fn();
        const onSelectBudget = vi.fn();
        rerender(<YearGrid {...props} setBudget={setBudget} onSelectBudget={onSelectBudget} />);
        await user.click(
            within(screen.getByText("Rent").closest<HTMLElement>("tr")!).getByRole("button", {
                name: "200",
            }),
        );
        await user.clear(screen.getByRole("textbox"));
        await user.type(screen.getByRole("textbox"), "321{Enter}");
        expect(onSelectBudget).toHaveBeenCalledWith({ categoryId: 3, year, month: 1 });
        expect(setBudget).toHaveBeenCalledWith(3, year, 1, 321_00);
        expect(props.setBudget).not.toHaveBeenCalled();
    });

    it("keeps the group expanded when clicking the row menu area", async () => {
        const { user, container, props } = renderGrid();
        await user.click(container.querySelector<HTMLElement>(".yg-row-menu")!);
        expect(props.setCollapsed).not.toHaveBeenCalled();
    });

    it("opens the add-category action without also collapsing its group", async () => {
        const { user, props } = renderGrid();

        await user.click(screen.getByLabelText("Add category"));

        expect(props.onAddCategory).toHaveBeenCalledWith(7);
        expect(props.setCollapsed).not.toHaveBeenCalled();
    });

    it("does not label an unknown January carry as a transfer", () => {
        const { props, rerender } = renderGrid();
        props.res.available.fill(100_00);
        props.res.income[0] = 50_00;
        props.res.budgetedTotal[0] = 20_00;
        rerender(<YearGrid {...props} prevRes={null} />);
        expect(screen.getByText("Carryover and transfers").previousSibling).toHaveTextContent(
            /^70$/,
        );
        expect(screen.queryByText("Not budgeted in Dec")).not.toBeInTheDocument();
        expect(screen.queryByText("Overspend in Dec")).not.toBeInTheDocument();
        expect(screen.queryByText("Net transfers in Jan")).not.toBeInTheDocument();
    });

    it("subtracts December carry before explaining January transfers", () => {
        const { props, rerender } = renderGrid();
        const prevRes = { ...props.res, year: year - 1, available: Array<number>(12).fill(100_00) };
        props.res.available.fill(125_00);
        rerender(<YearGrid {...props} prevRes={prevRes} />);
        expect(screen.getByText("Net transfers in Jan").previousSibling).toHaveTextContent(/^25$/);
    });

    it("separates net transfers from income when the previous month is known", () => {
        const { props, rerender } = renderGrid();
        props.res.available[0] = 4_500_00;
        props.res.available.fill(4_580_00, 1);
        props.res.income[1] = 30_00;

        rerender(<YearGrid {...props} />);

        expect(screen.getByText("Income for Feb").previousSibling).toHaveTextContent(/^30$/);
        expect(screen.getByText("Net transfers in Feb").previousSibling).toHaveTextContent(/^50$/);
    });

    it.each(["available", "cashDeficit"] as const)(
        "does not infer a transfer without December %s",
        (field) => {
            const { props, rerender } = renderGrid();
            props.res.available.fill(600_00);
            const prevRes = { ...props.res, year: year - 1, [field]: [] };

            rerender(<YearGrid {...props} prevRes={prevRes} />);

            expect(screen.queryByText("Net transfers in Jan")).not.toBeInTheDocument();
        },
    );

    it("explains January from the previous year and later months from this year", () => {
        const { props, rerender } = renderGrid();
        props.res.available[0] = 910_00;
        props.res.available.fill(1_220_00, 1);
        props.res.cashDeficit[0] = -90_00;
        props.res.income[0] = 700_00;
        props.res.budgetedTotal[0] = 300_00;
        props.res.income[1] = 800_00;
        props.res.refunds[1] = 350_00;
        props.res.budgetedTotal[1] = 400_00;
        const prevRes = {
            year: year - 1,
            available: Array.from({ length: 12 }, (): number => 0),
            refunds: Array.from({ length: 12 }, (): number => 0),
            cashDeficit: Array.from({ length: 12 }, (): number => 0),
            overspent: Array.from({ length: 12 }, (): number => 0),
            income: Array.from({ length: 12 }, (): number => 0),
            budgetedTotal: Array.from({ length: 12 }, (): number => 0),
            byCategory: new Map(),
        };
        prevRes.available[11] = 600_00;
        prevRes.cashDeficit[11] = -40_00;

        rerender(<YearGrid {...props} prevRes={prevRes} />);

        expect(screen.getByText("Not budgeted in Dec").previousSibling).toHaveTextContent("600");
        expect(screen.getByText("Overspend in Dec").previousSibling).toHaveTextContent("-40");
        expect(screen.getByText("Net transfers in Jan").previousSibling).toHaveTextContent(/^-50$/);
        expect(screen.getByText("Not budgeted in Jan").previousSibling).toHaveTextContent("910");
        expect(screen.queryByText("Net transfers in Feb")).not.toBeInTheDocument();
        expect(screen.queryByText(/Prior purchase refunds/)).not.toBeInTheDocument();
        expect(screen.getByText("Income for Feb").previousSibling).toHaveTextContent("800");
        expect(screen.getByText("Budgeted in Feb").previousSibling).toHaveTextContent("-400");
    });

    it("reports the selected category budget with its one-based month", async () => {
        const { user, props } = renderGrid();
        const row = screen.getByText("Groceries").closest<HTMLElement>("tr")!;

        await user.click(within(row).getByRole("button", { name: "1 000" }));

        expect(props.onSelectBudget).toHaveBeenCalledWith({ categoryId: 2, year, month: 1 });
    });
});
