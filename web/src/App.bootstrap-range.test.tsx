import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { Suspense } from "react";
import { Ledger } from "../mfk/mfk_wasm.js";
import App from "./App.jsx";
import BudgetPage from "./pages/BudgetPage.jsx";
import { api } from "./api.js";
import { computeRange } from "./engine/budget.js";
import * as budget from "./engine/budget.js";
import { PendingReport } from "./engine/reportWorker.js";
import { useStore } from "./store.js";
import {
    act,
    buildSnapshot,
    renderUI,
    resetStore,
    screen,
    setPath,
    waitFor,
} from "./test/render.jsx";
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
    vi.restoreAllMocks();
    vi.useRealTimers();
    setPath("/");
});

it("requires a loaded snapshot before rendering year controls", () => {
    expect(() =>
        renderUI(<BudgetPage results={new Map()} firstYear={2020} lastYear={2027} />),
    ).toThrow("budget page requires a loaded snapshot");
});

it("keeps a saved assignment visible when an unrelated future year exceeds the range limit", async () => {
    const snapshot = wideBootstrap();
    localStorage.setItem("monori_token", "session");
    vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
    vi.mocked(api.recurring).mockResolvedValue({
        rows: [],
        createdTransactionIds: [],
        dueReminderIds: [],
        materializationTruncated: false,
    });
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

it("keeps the year picker available after an unsupported year and recovers without reloading", async () => {
    const snapshot = wideBootstrap();
    useStore.setState({ snapshot, loading: false });
    const { user } = renderUI(
        <BudgetPage
            results={snapshot.budgetView!.initial!.results}
            firstYear={2020}
            lastYear={9001}
        />,
    );
    await user.click(screen.getByRole("button", { name: String(YEAR) }));
    await user.type(screen.getByRole("textbox", { name: "Search" }), "9000");
    await user.click(screen.getByRole("option", { name: "9000" }));
    expect(screen.getByRole("alert")).toHaveTextContent("9000");
    expect(screen.queryByRole("region", { name: "Year budget grid" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "9000" }));
    await user.type(screen.getByRole("textbox", { name: "Search" }), String(YEAR));
    await user.click(screen.getByRole("option", { name: String(YEAR) }));
    expect(screen.getByRole("region", { name: "Year budget grid" })).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(api.putBudget).not.toHaveBeenCalled();
});

it("suspends on a pending year report rather than showing a calculation error", async () => {
    const snapshot = wideBootstrap();
    useStore.setState({ snapshot, loading: false });
    const pending = new PendingReport();
    let ready = false;
    vi.spyOn(budget, "computeRange").mockImplementation(() => {
        if (!ready) throw pending;
        return snapshot.budgetView!.initial!.results;
    });
    renderUI(
        <Suspense fallback={<p>Loading budget year</p>}>
            <BudgetPage results={new Map()} firstYear={2020} lastYear={9001} />
        </Suspense>,
    );
    expect(screen.getByText("Loading budget year")).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await act(async () => {
        ready = true;
        pending.finish();
    });
    expect(screen.getByRole("region", { name: "Year budget grid" })).toBeVisible();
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
