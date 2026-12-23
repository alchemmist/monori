import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { Ledger } from "../mfk/mfk_wasm.js";
import App from "./App.jsx";
import BudgetPage from "./pages/BudgetPage.jsx";
import { api } from "./api.js";
import { computeRange } from "./engine/budget.js";
import { useStore } from "./store.js";
import { buildSnapshot, renderUI, resetStore, screen, setPath, waitFor } from "./test/render.jsx";
import type { Snapshot } from "./types.js";

vi.mock("./api.js");
const YEAR = 2026;

function wideBootstrap(): Snapshot {
    const original = buildSnapshot({
        groups: [{ id: 2, name: "Living", kind: "expense" }],
        categories: Array.from({ length: 20 }, (_, i) => ({
            id: i + 2,
            groupId: 2,
            name: i === 0 ? "Groceries" : `Unused ${i}`,
        })),
        budgets: [
            { categoryId: 2, year: YEAR, month: 1, amount: 555 },
            { categoryId: 2, year: 9000, month: 1, amount: 1 },
        ],
        transactionsTotal: 0,
    });
    const ledger = new Ledger([]);
    const packet = ledger.budget_basis(JSON.stringify({ snapshot: original, floor: "2020-01" }));
    ledger.free();
    const snapshot: Snapshot = {
        ...original,
        budgetView: {
            original,
            packet,
            counts: {},
            floor: 2020,
            start: 2020,
            first: 2020,
            last: YEAR,
        },
    };
    const results = computeRange(snapshot, 2020, YEAR);
    snapshot.budgetView!.initial = {
        year: YEAR,
        results: new Map([...results].filter(([year]) => year >= YEAR - 1)),
    };
    expect(() => computeRange(snapshot, 2020, 9001)).toThrow("invalid_range");
    return snapshot;
}

beforeEach(() => {
    resetStore();
    localStorage.clear();
    vi.resetAllMocks();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-07-01T12:00:00"));
    setPath("/budget");
});
afterEach(() => {
    vi.useRealTimers();
    setPath("/");
});

it("keeps a saved assignment visible when an unrelated future year exceeds the range limit", async () => {
    const snapshot = wideBootstrap();
    localStorage.setItem("monori_token", "session");
    vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
    vi.mocked(api.snapshot).mockResolvedValue(snapshot);
    vi.mocked(api.putBudget).mockResolvedValue({ ok: true });
    const { user, container } = renderUI(
        <MemoryRouter initialEntries={["/budget"]}>
            <App theme="light" onThemeChange={() => {}} />
        </MemoryRouter>,
    );
    await waitFor(() =>
        expect(container.querySelector(".budget-cell[role=button]")).not.toBeNull(),
    );
    await user.click(screen.getByText("Groceries").closest("tr")!.querySelector(".budget-cell")!);
    const input = screen.getByRole("textbox");
    await user.clear(input);
    await user.type(input, "600");
    await user.keyboard("{Enter}");
    await waitFor(() =>
        expect(api.putBudget).toHaveBeenCalledWith({
            categoryId: 2,
            year: YEAR,
            month: 1,
            amount: 60000,
            expectedAmount: 555,
        }),
    );
    await waitFor(() =>
        expect(
            [...container.querySelectorAll(".budget-cell")].some(
                (cell) => cell.textContent === "600",
            ),
        ).toBe(true),
    );
    expect(screen.queryByText(/Cannot calculate this ledger/)).not.toBeInTheDocument();
});

it("calculates only the selected year when the supplied partial map does not contain it", () => {
    const snapshot = wideBootstrap();
    useStore.setState({ snapshot, loading: false });
    const results = new Map(
        [...snapshot.budgetView!.initial!.results].filter(([year]) => year < YEAR),
    );
    renderUI(<BudgetPage results={results} firstYear={2020} lastYear={9001} />);
    expect(screen.getByText("Groceries")).toBeVisible();
    expect(screen.getByText(`Jan ${YEAR}`)).toBeVisible();
});
