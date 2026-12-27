import { MemoryRouter } from "react-router-dom";
import { beforeEach, afterEach, it, expect, vi } from "vitest";
import { renderUI, resetStore, seed, tx, screen, fireEvent } from "../test/render.jsx";
import { addFilter } from "../test/transactionFilter.js";
import { useStore } from "../store.js";
import { TransactionDock } from "./TransactionDock.jsx";
import TransactionsPage from "./TransactionsPage.jsx";
import RulesPage from "./rules/RulesPage.jsx";
import * as engine from "./rules/model.js";

beforeEach(() => {
    resetStore();
    window.history.replaceState({}, "", "/transactions");
});
afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

it("resizes the dock to its observed action width", () => {
    const disconnect = vi.fn();
    vi.stubGlobal(
        "ResizeObserver",
        class {
            constructor(private notify: (entries: { contentRect: { width: number } }[]) => void) {}
            observe() {
                this.notify([{ contentRect: { width: 274 } }]);
            }
            disconnect = disconnect;
        },
    );
    const { unmount } = renderUI(<TransactionDock>Actions</TransactionDock>);
    expect(screen.getByRole("group", { name: "Transaction actions" })).toHaveStyle({
        width: "274px",
    });
    unmount();
    expect(disconnect).toHaveBeenCalled();
});
it("edits a comment and preserves the only category in an archived group", async () => {
    seed({
        categories: [{ id: 2, groupId: 2, name: "Legacy", archived: true }],
        transactions: [tx(7, { categoryId: 2, amount: -1000 })],
    });
    const updateTransaction = vi.fn();
    useStore.setState({ updateTransaction });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByRole("button", { name: "Comment" }));
    await user.keyboard("Note{Enter}");
    expect(updateTransaction).toHaveBeenCalledWith(7, { comment: "Note" });
    await user.click(screen.getByRole("button", { name: "Legacy" }));
    expect(
        await screen.findByRole("option", { name: "Legacy", selected: true }),
    ).toBeInTheDocument();
});
it("shows an archived group for a legacy zero amount row with no surviving group", async () => {
    seed({
        categories: [{ id: 2, groupId: 42, name: "Legacy", archived: true }],
        transactions: [tx(7, { categoryId: 2, amount: 0 })],
    });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByRole("button", { name: "Legacy" }));
    expect(await screen.findByText("Archived")).toBeVisible();
});
it("changes a split category without rewriting the other part", async () => {
    const splits = [
        { id: 31, categoryId: 2, amount: -700, comment: "one" },
        { id: 32, categoryId: 3, amount: -300, comment: "two" },
    ];
    seed({ transactions: [tx(7, { amount: -1000, categoryId: null, splits })] });
    const replaceTransactionSplits = vi.fn();
    useStore.setState({ replaceTransactionSplits });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByLabelText("split · 2"));
    await user.click(screen.getByRole("button", { name: "Groceries" }));
    await user.click(await screen.findByRole("option", { name: "Rent" }));
    expect(replaceTransactionSplits).toHaveBeenCalledWith(7, [
        { categoryId: 3, amount: -700, comment: "one" },
        { categoryId: 3, amount: -300, comment: "two" },
    ]);
});
it("shows a missing split account and reports a rejected category change", async () => {
    const splits = [{ id: 31, categoryId: 2, amount: -700, comment: "one" }];
    seed({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [tx(7, { accountId: 99, amount: -700, categoryId: null, splits })],
    });
    const notify = vi.fn();
    useStore.setState({
        notify,
        replaceTransactionSplits: vi.fn().mockRejectedValue(new Error("Update rejected")),
    });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByLabelText("split · 1"));
    const category = screen.getByRole("button", { name: "Groceries" });
    expect(category.closest("tr")).toHaveTextContent("—");
    await user.click(category);
    await user.click(await screen.findByRole("option", { name: "Rent" }));
    expect(notify).toHaveBeenCalledWith({
        title: "Failed to update split category",
        content: "Error: Update rejected",
        theme: "danger",
    });
});
it.each(["Date", "Account", "Card", "Currency", "Category", "Amount", "Hide"])(
    "removes the %s chip without losing the ledger",
    async (name) => {
        seed({
            accounts: [{ id: 1 }, { id: 2 }],
            transactions: [tx(1, { card: "1234", currency: "RUB" })],
        });
        useStore.setState({ loadHiddenTx: vi.fn() });
        const { user } = renderUI(<TransactionsPage />);
        const label = `Remove ${name} filter`;
        if (!screen.queryByLabelText(label)) {
            await addFilter(user, name);
            await user.keyboard("{Escape}");
        }
        fireEvent.click(screen.getByLabelText(label));
        expect(screen.queryByLabelText(label)).toBeNull();
        expect(screen.getByText("tx 1")).toBeVisible();
    },
);
it.each([false, true])("handles compact coverage preview failure: %s", async (failed) => {
    const original = window.matchMedia.bind(window);
    vi.spyOn(window, "matchMedia").mockImplementation((query) => {
        const media = original(query);
        if (query.includes("1166px")) Object.defineProperty(media, "matches", { value: true });
        return media;
    });
    vi.spyOn(engine, "read").mockResolvedValue({
        version: 1,
        revision: 0,
        rules: [engine.newRule(2, "Food")],
    });
    vi.spyOn(engine, "stats").mockResolvedValue({
        total: 1,
        covered: 1,
        pending: 0,
        conflicts: 0,
        conflicting: [],
        counts: {},
        suggestions: 0,
    });
    const preview = vi.spyOn(engine, "preview");
    if (failed) preview.mockRejectedValue(new Error("Preview unavailable"));
    else preview.mockReturnValue(new Promise(() => {}));
    vi.spyOn(engine, "activity").mockResolvedValue([]);
    renderUI(
        <MemoryRouter>
            <RulesPage snapshot={seed({ transactions: [tx(1)] })} />
        </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("Coverage"));
    if (failed) {
        expect(await screen.findByText("Preview unavailable")).toBeVisible();
        expect(screen.queryByText("Calculating coverage…")).toBeNull();
        return;
    }
    expect(await screen.findByText("Calculating coverage…")).toBeVisible();
    fireEvent.click(screen.getByText("All rules"));
    fireEvent.click(await screen.findByText("Food"));
    expect(screen.getByPlaceholderText("Rule name")).toHaveValue("Food");
});
