import { addFilter } from "../test/transactionFilter.js";
import { Ledger } from "../../mfk/mfk_wasm.js";
import { ledgers, nativeSnapshot } from "../engine/ledger.js";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
    act,
    fireEvent,
    renderUI,
    resetStore,
    screen,
    seed,
    tx,
    waitFor,
    within,
} from "../test/render.jsx";
import { api } from "../api.js";
import { useStore } from "../store.js";
import TransactionsPage from "./TransactionsPage.jsx";

vi.mock("../api.js");
vi.mock("../components/ImportDialog.jsx", () => ({
    default: ({ onClose }: { onClose: () => void }) => (
        <button onClick={onClose}>Close import</button>
    ),
}));
vi.mock("../components/TransferDialog.jsx", () => ({
    default: ({ accounts, onClose }: { accounts: unknown[]; onClose: () => void }) => (
        <button onClick={onClose}>Transfer with {accounts.length} accounts</button>
    ),
}));

const accounts = [
    { id: 1, name: "Card", archived: false },
    { id: 2, name: "Savings", archived: false },
    { id: 3, name: "Old card", archived: true },
];
const groups = [{ id: 2, name: "Living", kind: "expense", sort: 1 }];
const categories = [
    { id: 2, groupId: 2, name: "Food", archived: false, sort: 1 },
    { id: 3, groupId: 2, name: "Archived", archived: true, sort: 2 },
];

describe("TransactionsPage", () => {
    beforeEach(() => {
        window.history.replaceState({}, "", "/transactions");
        resetStore();
        vi.clearAllMocks();
    });

    it("uses the complete Rust ledger for category and text filters in canonical order", () => {
        window.history.replaceState({}, "", "/transactions?category=2");
        const rows = [
            tx(1),
            tx(2, { comment: "match" }),
            tx(3, { categoryId: 3, comment: "match" }),
        ].map((t) => ({ ...t, hidden: false, splits: [], refundIds: [], refundAmounts: {} }));
        const state = seed({ transactions: rows });
        const index = new Ledger(state.transactions);
        const select = vi.spyOn(index, "select");
        ledgers.set(state.transactions, index);
        renderUI(<TransactionsPage />);
        fireEvent.change(screen.getByPlaceholderText("Search description or comment"), {
            target: { value: "match" },
        });
        expect(select).toHaveBeenCalled();
        expect(screen.getByLabelText("Select transaction 2")).toBeInTheDocument();
        expect(screen.queryByLabelText("Select transaction 1")).not.toBeInTheDocument();
        expect(screen.queryByLabelText("Select transaction 3")).not.toBeInTheDocument();
    });

    it("summarizes filtered rows until a checkbox selection overrides them", () => {
        seed({
            accounts,
            transactions: [
                tx(1, { amount: -1245 }),
                tx(2, { amount: 100 }),
                tx(3, { description: "other" }),
            ],
        });
        renderUI(<TransactionsPage />);
        const summary = screen.getByLabelText("Transaction summary");
        expect(summary).toHaveTextContent("Count 3Sum -21,45 ₽");
        fireEvent.change(screen.getByPlaceholderText("Search description or comment"), {
            target: { value: "tx" },
        });
        expect(summary).toHaveTextContent("Count 2Sum -11,45 ₽");
        const box = screen.getByLabelText("Select transaction 2");
        fireEvent.click(box);
        expect(summary).toHaveTextContent("Selected 1Sum 1,00 ₽");
        const selection = window.getSelection()!;
        selection.selectAllChildren(within(summary).getByText("1,00 ₽"));
        expect(copy()).toBeUndefined();
        selection.removeAllRanges();
        expect(copy()).toContain("tx 2");
        fireEvent.click(box);
        expect(summary).toHaveTextContent("Count 2Sum -11,45 ₽");
    });

    it("shows original currencies on rows and sums their reporting amounts", () => {
        seed({
            baseCurrency: "GBP",
            accounts: [{ ...accounts[0]!, currency: "USD" }],
            transactions: [
                tx(1, { amount: -1245, baseAmount: -990 }),
                tx(2, { currency: "EUR", amount: 100, baseAmount: 85 }),
            ],
        });
        renderUI(<TransactionsPage />);
        expect(screen.getByText("-12,45 $")).toBeInTheDocument();
        expect(screen.getByText("1,00 €")).toBeInTheDocument();
        const summary = screen.getByLabelText("Transaction summary");
        expect(summary).toHaveTextContent("Count 2Sum -9,05 £");
        fireEvent.click(screen.getByLabelText("Select transaction 2"));
        expect(summary).toHaveTextContent("Selected 1Sum 0,85 £");
    });

    function copy(target: HTMLElement = document.body) {
        const setData = vi.fn();
        fireEvent.copy(target, { clipboardData: { setData } });
        return setData.mock.calls[0]?.[1] as string | undefined;
    }

    it("clears selected transactions on Escape", async () => {
        seed({ accounts, transactions: [tx(1), tx(2)] });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select all transactions"));
        expect(screen.getByLabelText("Deselect all transactions")).toBeChecked();
        await user.keyboard("{Escape}");
        expect(screen.getByLabelText("Select all transactions")).not.toBeChecked();
    });

    it("selects and copies the full filtered ledger across virtual windows", async () => {
        seed({
            accounts,
            transactions: [
                ...Array.from({ length: 100 }, (_, i) => tx(i + 1)),
                tx(101, { description: "excluded" }),
            ],
        });
        const { container } = renderUI(<TransactionsPage />);
        const search = screen.getByPlaceholderText("Search description or comment");
        fireEvent.change(search, { target: { value: "tx" } });
        expect(fireEvent.keyDown(search, { ctrlKey: true, key: "a" })).toBe(true);
        expect(screen.getByLabelText("Select all transactions")).not.toBeChecked();
        expect(fireEvent.keyDown(document.body, { ctrlKey: true, key: "ф", code: "KeyA" })).toBe(
            false,
        );
        expect(screen.getByLabelText("Deselect all transactions")).toBeChecked();
        expect(copy(search)).toBeUndefined();
        const csv = copy()!;
        expect(csv.split("\r\n")).toHaveLength(101);
        expect(csv).not.toContain("excluded");
        const first = screen.getAllByLabelText(/^Select transaction /)[0]!;
        const body = container.querySelector("tbody")!;
        vi.spyOn(body, "getBoundingClientRect").mockReturnValue(
            DOMRect.fromRect({ y: -50 * first.closest("tr")!.getBoundingClientRect().height }),
        );
        fireEvent.scroll(window);
        await waitFor(() => expect(first).not.toBeInTheDocument());
        expect(screen.getAllByLabelText(/^Select transaction /)[0]).toBeChecked();
        expect(copy()).toBe(csv);
    });

    it("copies only checked transactions as escaped CSV and leaves native copy alone otherwise", () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, { description: 'Cafe, "A"', amount: -1234, comment: "one\ntwo" }),
                tx(2, { comment: "=1+2" }),
                tx(3),
            ],
        });
        renderUI(<TransactionsPage />);
        expect(copy()).toBeUndefined();
        fireEvent.keyDown(document.body, { metaKey: true, key: "a" });
        const box = screen.getByLabelText("Select transaction 3");
        fireEvent.click(box);
        const csv = copy(box)!;
        expect(csv).toContain('2026-03-05,"Cafe, ""A""",-12.34,,Card,Food,"one\ntwo"');
        expect(csv).toContain("tx 2,-10.00,,Card,Food,'=1+2");
        expect(csv).not.toContain("tx 3");
    });

    it("offers nearby actions only on the first checkbox click", async () => {
        seed({ accounts, transactions: [tx(1), tx(2)] });
        const { user } = renderUI(<TransactionsPage />);
        const first = screen.getByLabelText("Select transaction 1");
        const second = screen.getByLabelText("Select transaction 2");
        await user.click(first);
        const menu = within(screen.getByRole("menu"));
        expect(menu.getByText("Split transaction")).toBeVisible();
        expect(menu.getByText("Delete transaction")).toBeVisible();
        await user.click(second);
        expect(screen.queryByRole("menu")).toBeNull();
        await user.click(second);
        expect(screen.queryByRole("menu")).toBeNull();
        expect(first).toBeChecked();
    });

    it("opens each bank operation of a selected transfer", async () => {
        const debit = "https://www.tbank.ru/mybank/operations/123";
        const credit = "https://bank.yandex.ru/my/transactions-history/456";
        seed({
            accounts,
            transactions: [
                tx(1, { transferId: "a", amount: -100, bankUrl: debit }),
                tx(2, { transferId: "a", amount: 100, accountId: 2, bankUrl: credit }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
        await user.keyboard("{Escape}");
        await user.click(screen.getByLabelText("Select transfer a"));
        const dock = within(screen.getByRole("group", { name: "Transaction actions" }));
        expect(
            dock.getByRole("link", { name: "Open transaction in T-Bank — Card" }),
        ).toHaveAttribute("href", debit);
        expect(
            dock.getByRole("link", { name: "Open transaction in Yandex Pay — Savings" }),
        ).toHaveAttribute("href", credit);
        await user.keyboard("{Escape}");
        await user.click(screen.getByLabelText("Show both transactions"));
        const out = screen.getByLabelText("Select transaction 1");
        const incoming = screen.getByLabelText("Select transaction 2");
        const pair = screen.getByLabelText("Select transfer a");
        expect(pair).not.toBeChecked();
        await user.click(out);
        expect(pair).toBePartiallyChecked();
        expect(
            within(await screen.findByRole("menu")).getByRole("menuitem", {
                name: /Open transaction in T-Bank/,
            }),
        ).toHaveAttribute("href", debit);
        expect(dock.getByRole("link")).toHaveAttribute("href", debit);
        expect(dock.queryByRole("button", { name: /Delete|Unmerge|Split/ })).toBeNull();
        await user.click(incoming);
        expect(pair).toBeChecked();
        expect(dock.getAllByRole("link")).toHaveLength(2);
        await user.click(out);
        expect(incoming).toBeChecked();
        expect(dock.getByRole("link")).toHaveAttribute("href", credit);
        await user.click(pair);
        expect(out).toBeChecked();
        expect(incoming).toBeChecked();
    });

    it("shows a bank action in the dock only for a single linked transaction", async () => {
        const bankUrl = "https://bank.yandex.ru/my/transactions-history/123";
        seed({ accounts, transactions: [tx(1, { bankUrl }), tx(2), tx(3)] });
        const { user } = renderUI(<TransactionsPage />);
        const dock = within(screen.getByRole("group", { name: "Transaction actions" }));
        const link = () => dock.queryByRole("link", { name: /Open transaction in Yandex Pay/ });
        const toggle = (id: number) =>
            user.click(screen.getByLabelText(`Select transaction ${id}`));
        expect(link()).toBeNull();
        await toggle(1);
        expect(link()).toHaveAttribute("href", bankUrl);
        await toggle(2);
        expect(link()).toBeNull();
        await toggle(3);
        expect(link()).toBeNull();
        await toggle(2);
        await toggle(3);
        expect(link()).toHaveAttribute("target", "_blank");
        await toggle(1);
        await toggle(2);
        expect(link()).toBeNull();
    });

    const key = "a".repeat(22);
    function openLink(
        link = key,
        hiddenTx: ReturnType<typeof tx>[] | null = [],
        path = "/transactions",
    ) {
        window.history.replaceState({}, "", `${path}?selection=${link}`);
        seed({ accounts, transactions: [tx(1), tx(2)] });
        useStore.setState({ loadHiddenTx: vi.fn(), hiddenTx });
        return renderUI(<TransactionsPage />);
    }

    it("shows only surviving members without checking them", async () => {
        vi.mocked(api.resolveTransactionLink).mockResolvedValueOnce({ ids: [1], size: 2 });
        openLink();
        expect(await screen.findByText(/1 unavailable/)).toBeInTheDocument();
        expect(screen.getByLabelText("Select transaction 1")).not.toBeChecked();
        expect(screen.queryByLabelText("Select transaction 2")).toBeNull();
        expect(screen.getByRole("link", { name: "Show all" })).toHaveAttribute(
            "href",
            "/transactions",
        );
    });
    it("waits for the hidden ledger before focusing a direct link once", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
        try {
            const uuid = "0195a72c-8e42-7b31-a5f0-92c8e71d460a";
            vi.mocked(api.resolveTransactionLink).mockResolvedValueOnce({ ids: [2], size: 1 });
            const { container } = openLink(uuid, null);
            expect(screen.getByText("Loading selection…")).toHaveAttribute("aria-live", "polite");
            expect(screen.queryByRole("link", { name: "Show all" })).toBeNull();
            await act(async () => {
                await Promise.resolve();
            });
            expect(api.resolveTransactionLink).toHaveBeenCalledWith(uuid);
            expect(useStore.getState().loadHiddenTx).toHaveBeenCalled();
            expect(screen.queryByText("Loading selection…")).toBeNull();
            expect(screen.queryByRole("link", { name: "Show all" })).toBeNull();
            expect(screen.getByLabelText("Select transaction 1")).not.toBeChecked();
            expect(scroll).not.toHaveBeenCalled();
            act(() => useStore.setState({ hiddenTx: [] }));
            const row = container.querySelector('[data-transaction-id="2"]');
            expect(scroll.mock.contexts).toContain(row);
            expect(row).toHaveAttribute("data-transfer-focus");
            act(() => {
                vi.advanceTimersByTime(4500);
            });
            act(() => useStore.setState({ hiddenTx: [] }));
            expect(row).not.toHaveAttribute("data-transfer-focus");
            expect(scroll).toHaveBeenCalledTimes(1);
        } finally {
            scroll.mockRestore();
            vi.useRealTimers();
        }
    });
    it.each([true, false])(
        "ignores a stale resolution after changing links (success: %s)",
        async (success) => {
            let finish!: () => void;
            const pending = new Promise<{ ids: number[]; size: number }>((resolve, reject) => {
                finish = () => {
                    if (success) resolve({ ids: [1], size: 2 });
                    else reject(new Error("expired"));
                };
            });
            vi.mocked(api.resolveTransactionLink)
                .mockReturnValueOnce(pending)
                .mockResolvedValueOnce({ ids: [1, 2], size: 2 });
            const { rerender } = openLink();
            window.history.replaceState({}, "", `/transactions?selection=${"b".repeat(22)}`);
            rerender(<TransactionsPage />);
            expect(await screen.findByText("2 transactions")).toBeInTheDocument();
            await act(async () => {
                finish();
                await Promise.resolve();
            });
            expect(screen.getByText("2 transactions")).toBeInTheDocument();
        },
    );

    it("waits for the linked row to enter the snapshot before jumping", async () => {
        vi.mocked(api.resolveTransactionLink).mockResolvedValueOnce({ ids: [3], size: 1 });
        const { container } = openLink();
        const notify = vi.fn();
        act(() => useStore.setState({ notify }));
        await screen.findByText("2 transactions");
        expect(notify).not.toHaveBeenCalled();
        const snapshot = useStore.getState().snapshot!;
        act(() =>
            useStore.setState({
                snapshot: { ...snapshot, transactions: [...snapshot.transactions, tx(3)] },
            }),
        );
        expect(container.querySelector('[data-transaction-id="3"]')).toHaveAttribute(
            "data-transfer-focus",
        );
    });
    it("does not scroll when the only linked transaction disappeared", async () => {
        const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
        try {
            vi.mocked(api.resolveTransactionLink).mockResolvedValueOnce({ ids: [], size: 1 });
            openLink();
            const notify = vi.fn();
            act(() => useStore.setState({ notify }));
            await screen.findByText("2 transactions");
            expect(scroll).not.toHaveBeenCalled();
            expect(notify).not.toHaveBeenCalled();
        } finally {
            scroll.mockRestore();
        }
    });
    it("does not report missing members of a complete selection", async () => {
        vi.mocked(api.resolveTransactionLink).mockResolvedValueOnce({ ids: [1, 2], size: 2 });
        openLink();
        expect(await screen.findByText("2 transactions")).toHaveAttribute("aria-live", "polite");
        expect(screen.queryByText(/unavailable/)).toBeNull();
        const reset = screen.getByRole("link", { name: "Show all" });
        fireEvent.mouseEnter(reset);
        expect(await screen.findByRole("tooltip", {}, { timeout: 3000 })).toHaveTextContent(
            "Only transactions from this link",
        );
    });
    it.each([
        ["invalid", "/transactions"],
        [key, "/demo/transactions"],
    ])("rejects %s locally on %s", (link, path) => {
        openLink(link, [], path);
        expect(screen.getByText("Link unavailable")).toBeInTheDocument();
        expect(api.resolveTransactionLink).not.toHaveBeenCalled();
    });
    it("does not expose rows for unavailable links", async () => {
        vi.mocked(api.resolveTransactionLink).mockRejectedValueOnce(new Error("unavailable"));
        openLink();
        expect(await screen.findByText("Link unavailable")).toBeInTheDocument();
        expect(screen.queryByLabelText("Select transaction 1")).toBeNull();
    });
    function openTransferLink(native: boolean, ids: number[]) {
        window.history.replaceState({}, "", `/transactions?selection=${key}`);
        vi.mocked(api.resolveTransactionLink).mockResolvedValueOnce({ ids, size: ids.length });
        const rows = [
            tx(1),
            tx(3, { transferId: "p", amount: -300 }),
            tx(4, { transferId: "p", amount: 300, accountId: 2 }),
        ].map((t) => ({
            ...t,
            baseAmount: t.amount,
            accountAmount: t.amount,
            hidden: false,
            splits: [],
            refundIds: [],
            refundAmounts: {},
        }));
        const state = seed({ accounts, transactions: rows });
        if (native)
            useStore.setState({ snapshot: nativeSnapshot(state, new Ledger(rows), rows.length) });
        useStore.setState({ loadHiddenTx: vi.fn(), hiddenTx: [] });
        return renderUI(<TransactionsPage createRule={vi.fn()} />);
    }

    it.each([false, true])(
        "keeps an unpaired leg in a group link without selecting its partner (native: %s)",
        async (native) => {
            const { user } = openTransferLink(native, [3, 1]);
            const leg = await screen.findByLabelText("Select transaction 3");
            expect(screen.queryByLabelText("Select transfer p")).toBeNull();
            expect(screen.queryByLabelText("Select transaction 4")).toBeNull();
            await user.click(screen.getByLabelText("Select all transactions"));
            expect(leg).toBeChecked();
            expect(screen.getByLabelText("Deselect all transactions")).toBeChecked();
            expect(screen.getByLabelText("Transaction summary")).toHaveTextContent("Selected 2");
            expect(
                screen.queryByRole("button", {
                    name: /Delete|Hide transactions|Create rule|Split transactions/,
                }),
            ).toBeNull();
            vi.mocked(api.createTransactionLink).mockResolvedValueOnce({ link: key });
            await user.click(screen.getByRole("button", { name: "Copy transaction link" }));
            expect(api.createTransactionLink).toHaveBeenCalledWith([3, 1]);
            await user.click(leg);
            expect(screen.getByRole("button", { name: "Delete transaction" })).toBeVisible();
        },
    );

    it.each([false, true])(
        "expands and focuses only the linked incoming leg (native: %s)",
        async (native) => {
            const { container } = openTransferLink(native, [4]);
            const leg = await screen.findByLabelText("Select transaction 4");
            expect(leg.closest("tr")).toHaveAttribute("data-transfer-focus");
            expect(container.querySelectorAll("tr[data-transfer-focus]")).toHaveLength(1);
            expect(screen.getByLabelText("Hide both transactions")).toHaveAttribute(
                "aria-expanded",
                "true",
            );
            expect(screen.getByLabelText("Select transaction 1")).not.toBeChecked();
        },
    );

    it.each([false, true])(
        "rejects hidden rows before creating a rule (mixed: %s)",
        async (mixed) => {
            window.history.replaceState({}, "", "/transactions?hidden=1");
            seed({ accounts, transactions: [tx(1)] });
            useStore.setState({ loadHiddenTx: vi.fn(), hiddenTx: [tx(2, { hidden: true })] });
            const createRule = vi.fn();
            const { user } = renderUI(<TransactionsPage createRule={createRule} />);
            await user.click(
                screen.getByLabelText(mixed ? "Select all transactions" : "Select transaction 2"),
            );
            await user.click(screen.getByRole("button", { name: "Create rule" }));
            expect(createRule).not.toHaveBeenCalled();
            expect(useStore.getState().toast?.title).toMatch(/hidden transactions/i);
            expect(screen.getByLabelText("Select transaction 2")).toBeChecked();
        },
    );

    it("includes both legs when copying a selected transfer", async () => {
        window.history.replaceState({}, "", `/transactions?selection=${key}`);
        vi.mocked(api.resolveTransactionLink).mockResolvedValueOnce({
            ids: [11, 12, 13, 14],
            size: 4,
        });
        seed({
            accounts,
            transactions: [
                tx(11, { amount: -300, transferId: "p" }),
                tx(12, { amount: 300, accountId: 2, transferId: "p" }),
                tx(13, { amount: -15, transferId: "other" }),
                tx(14, { amount: 15, accountId: 2, transferId: "other" }),
            ],
        });
        useStore.setState({ loadHiddenTx: vi.fn() });
        vi.mocked(api.createTransactionLink).mockResolvedValueOnce({ link: key });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(await screen.findByLabelText("Select transfer p"));
        expect(screen.queryByRole("button", { name: "FNS receipt" })).toBeNull();
        await user.click(screen.getByRole("button", { name: "Copy transaction link" }));
        expect(api.createTransactionLink).toHaveBeenCalledWith([11, 12]);
        expect(useStore.getState().toast?.title).toBe("Link to 2 transactions copied");
    });

    it("does not offer receipt linking for a mixed transfer and purchase selection", async () => {
        seed({
            accounts,
            transactions: [
                tx(1),
                tx(11, { amount: -300, transferId: "p" }),
                tx(12, { amount: 300, accountId: 2, transferId: "p" }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
        await user.keyboard("{Escape}");
        await user.click(screen.getByLabelText("Select transaction 1"));
        await user.click(screen.getByLabelText("Select transfer p"));
        expect(screen.queryByRole("button", { name: "FNS receipt" })).toBeNull();
    });

    it("opens and closes receipts for a single transaction from the dock", async () => {
        seed({ accounts, transactions: [tx(1), tx(2)] });
        const choices = vi.mocked(api).receiptChoices.mockResolvedValueOnce([]);
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select transaction 1"));
        await user.click(screen.getByRole("button", { name: "FNS receipt" }));
        expect(choices).toHaveBeenCalledWith(1);
        await user.click(await screen.findByRole("button", { name: "Close dialog" }));
        expect(screen.queryByRole("dialog")).toBeNull();
        await user.click(screen.getByLabelText("Select transaction 2"));
        expect(screen.queryByRole("button", { name: "FNS receipt" })).toBeNull();
    });

    it("copies selected rows without dropping the selection on failure", async () => {
        seed({ accounts, transactions: [tx(1)] });
        const notify = vi.fn();
        useStore.setState({ notify });
        vi.mocked(api.createTransactionLink)
            .mockResolvedValueOnce({ link: key })
            .mockResolvedValueOnce({ link: key })
            .mockRejectedValueOnce(new Error("offline"));
        const { user } = renderUI(<TransactionsPage />);
        const row = screen.getByLabelText("Select transaction 1");
        await user.click(row);
        const copy = screen.getByRole("button", { name: "Copy transaction link" });
        expect(screen.getByText("1 transactions")).not.toHaveAttribute("aria-live");
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        try {
            await act(async () => {
                fireEvent.click(copy);
            });
            expect(api.createTransactionLink).toHaveBeenCalledWith([1]);
            expect(notify).toHaveBeenCalledWith({ title: "Link to 1 transaction copied" });
            expect(copy).toHaveAccessibleName("Transaction link copied");
            act(() => {
                vi.advanceTimersByTime(1200);
            });
            await act(async () => {
                fireEvent.click(copy);
            });
            act(() => {
                vi.advanceTimersByTime(600);
            });
            expect(copy).toHaveAccessibleName("Transaction link copied");
            act(() => {
                vi.advanceTimersByTime(1200);
            });
            expect(copy).toHaveAccessibleName("Copy transaction link");
        } finally {
            vi.useRealTimers();
        }
        expect(await navigator.clipboard.readText()).toBe(
            `${location.origin}/transactions?selection=${key}`,
        );
        await user.click(copy);
        expect(notify).toHaveBeenCalledWith({ title: "Could not copy transaction link" });
        expect(row).toBeChecked();
    });

    it.each(["2026-03-01", "2026-03-03"])("focuses both suggested rows through %s", (end) => {
        window.history.replaceState({}, "", "/transactions?transferPair=10,11");
        seed({
            accounts,
            transactions: [
                tx(10, { amount: -500, date: end }),
                tx(11, { amount: 500, date: "2026-03-01" }),
                tx(12, { date: end }),
                tx(13, { date: "2026-03-04" }),
            ],
        });
        const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
        const { container } = renderUI(<TransactionsPage />);
        const row = (id: number) => container.querySelector(`[data-transaction-id="${id}"]`);
        expect(scroll.mock.contexts).toContain(row(10));
        scroll.mockRestore();
        expect(row(10)).toHaveAttribute("data-transfer-focus");
        expect(row(11)).toHaveAttribute("data-transfer-focus");
        expect(row(12)).not.toHaveAttribute("data-transfer-focus");
        expect(row(13)).toBeNull();
        expect(screen.getByText(`01.03.2026 – ${end.slice(-2)}.03.2026`)).toBeInTheDocument();
    });

    it("selects every eligible row and clears full or partial selections", async () => {
        seed({
            accounts,
            transactions: [
                tx(1, { amount: 500 }),
                tx(2, { amount: -500 }),
                tx(3, { amount: 800 }),
                tx(4, { amount: 0 }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        const all = screen.getByLabelText("Select all transactions");
        await user.click(all);
        expect(all).toBeChecked();
        expect(all).not.toBePartiallyChecked();
        expect(screen.getAllByLabelText(/^Select transaction /)).toHaveLength(4);
        expect(screen.queryByRole("button", { name: "Merge as transfer" })).toBeNull();
        await user.click(all);
        expect(all).not.toBeChecked();
        expect(all).not.toBePartiallyChecked();
        await user.click(screen.getByLabelText("Select transaction 1"));
        expect(all).toBePartiallyChecked();
        expect(all).not.toBeChecked();
        await user.click(screen.getByLabelText("Select transaction 1"));
        expect(all).not.toBeChecked();
        expect(all).not.toBePartiallyChecked();
        await user.click(screen.getByLabelText("Select transaction 1"));
        await user.click(all);
        expect(screen.getByLabelText("Select transaction 1")).not.toBeChecked();
    });

    it("clears stale selection and preserves archived accounts", async () => {
        seed({
            accounts,
            transactions: [
                tx(7, { amount: 5000, accountId: 2, description: "Saving" }),
                tx(8, { amount: -6000, accountId: 3, description: "Old" }),
            ],
        });
        const linkTransfer = vi.fn().mockRejectedValue(new Error("offline"));
        const notify = vi.fn();
        useStore.setState({ linkTransfer, notify });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select transaction 7"));
        expect(screen.queryByRole("button", { name: "Merge as transfer" })).toBeNull();
        const search = screen.getByLabelText("Search description or comment");
        await user.type(search, "Old");
        await user.clear(search);
        expect(screen.getByLabelText("Select transaction 7")).not.toBeChecked();
        await user.click(screen.getByLabelText("Select all transactions"));
        await user.click(screen.getByRole("button", { name: "Merge as transfer" }));
        expect(screen.getByText(/Amounts differ/)).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Merge" }));
        expect(notify).toHaveBeenCalledWith(
            expect.objectContaining({ title: "Failed to merge transfer" }),
        );
        await user.click(screen.getByRole("button", { name: "Cancel" }));
    });

    it("hides conversion and merge when there is no second account", async () => {
        seed({
            accounts: [accounts[0]!],
            transactions: [
                tx(1, { accountId: 1, amount: -500 }),
                tx(2, { accountId: 1, amount: 500 }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select transaction 1"));
        expect(screen.queryByRole("button", { name: "Convert to transfer" })).toBeNull();
        await user.click(screen.getByLabelText("Select transaction 2"));
        expect(screen.queryByRole("button", { name: "Merge as transfer" })).toBeNull();
    });

    it("links two selected rows in outflow order without creating a third", async () => {
        seed({
            accounts,
            transactions: [
                tx(7, { amount: 5000, accountId: 2 }),
                tx(8, { amount: -5000, accountId: 1 }),
            ],
        });
        const linkTransfer = vi.fn().mockResolvedValue("manual");
        useStore.setState({ linkTransfer });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select transaction 7"));
        expect(screen.queryByRole("button", { name: "Merge as transfer" })).toBeNull();
        await user.click(screen.getByLabelText("Select transaction 8"));
        await user.click(screen.getByRole("button", { name: "Merge as transfer" }));
        await user.click(await screen.findByRole("button", { name: "Merge" }));
        expect(linkTransfer).toHaveBeenCalledWith(8, 7, {
            originalAccounts: [1, 2],
            accountNames: ["Card", "Savings"],
        });
    });

    it("edits a row without dropping its timestamp, sign or fractional amount", async () => {
        seed({
            accounts,
            transactions: [
                tx(7, { date: "2025-03-04T11:12:13", description: "Test", amount: 123450 }),
            ],
        });
        const updateTransaction = vi.fn();
        useStore.setState({ updateTransaction });
        const { user, container } = renderUI(<TransactionsPage />);
        const row = within(container.querySelector<HTMLElement>("[data-transaction-id='7']")!);
        const edit = async (name: string, text: string) => {
            await user.click(row.getByRole("button", { name }));
            await user.keyboard(text);
        };
        await user.click(row.getByRole("button", { name: "Choose date" }));
        expect(await screen.findByRole("button", { name: "4 March 2025" })).toHaveAttribute(
            "data-selected",
        );
        await user.click(screen.getByRole("button", { name: "4 March 2025" }));
        expect(updateTransaction).not.toHaveBeenCalled();
        await edit("Date", "9.2.2026{Enter}");
        expect(updateTransaction).toHaveBeenCalledWith(7, { date: "2026-02-09T11:12:13" });
        await edit("Description", "New{Enter}");
        expect(updateTransaction).toHaveBeenCalledWith(7, { description: "New" });
        expect(row.getByRole("button", { name: "Amount" })).toHaveClass("tx-edit");
        expect(container.querySelector(".tx-amount")).toHaveClass("money_pos");
        expect(container.querySelector(".tx-amount")).toHaveTextContent("1 234,50 ₽");
        await edit("Amount", "-9876,54{Enter}");
        expect(updateTransaction).toHaveBeenCalledWith(7, { amount: -987654 });
        for (const text of ["{Backspace}{Enter}", "-{Enter}", "1234.50{Enter}", "2{Escape}"])
            await edit("Amount", text);
        expect(updateTransaction).toHaveBeenCalledTimes(3);
    });

    it.each([0, 1, 2])(
        "enables actions and account filters for %i active accounts",
        async (count) => {
            seed({ accounts: accounts.slice(0, count), transactions: [tx(1, { amount: 0 })] });
            const { container } = renderUI(<TransactionsPage />);
            expect(container.querySelector(".money_pos")).toBeNull();
            expect(Boolean(screen.queryByRole("button", { name: "Add transaction" }))).toBe(
                count > 0,
            );
            for (const name of ["Transfer", "Find transfers"])
                expect(Boolean(screen.queryByRole("button", { name }))).toBe(count > 1);
            expect(container.querySelector(".tx-dock button:disabled")).toBeNull();
            fireEvent.click(screen.getByRole("button", { name: "Add filter" }));
            await screen.findByRole("menuitem", { name: "Amount" });
            expect(Boolean(screen.queryByRole("menuitem", { name: "Account" }))).toBe(count > 1);
        },
    );

    it("keeps statement import and opens FNS sync with no accounts or transactions", async () => {
        seed({ accounts: [], transactions: [] });
        const { user } = renderUI(<TransactionsPage />);
        const dock = screen.getByRole("group", { name: "Transaction actions" });
        expect(within(dock).getAllByRole("button")).toHaveLength(2);
        await user.hover(within(dock).getByRole("button", { name: "Import statement" }));
        expect((await screen.findAllByText("Import statement")).length).toBeGreaterThan(0);
        await user.click(within(dock).getByRole("button", { name: "FNS receipts" }));
        expect(useStore.getState().tabs).toMatchObject([
            { kind: "fns-sync", props: {}, key: "fns-sync" },
        ]);
    });

    it("hides merge and split for transactions with linked refunds", async () => {
        seed({
            transactions: [
                tx(1, { amount: -500, refundIds: [2] }),
                tx(2, { amount: 500, refundOfId: 1 }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select all transactions"));
        for (const name of ["Merge as transfer", "Split transactions"]) {
            expect(screen.queryByRole("button", { name })).toBeNull();
        }
    });

    it("opens each toolbar action", async () => {
        seed({ accounts, transactions: [] });
        const openTab = vi.fn();
        useStore.setState({ openTab });
        const { user } = renderUI(<TransactionsPage />);
        const click = (name: string) => user.click(screen.getByRole("button", { name }));
        await click("Add transaction");
        expect(openTab).toHaveBeenCalledWith("tx-new", {}, "tx-new");
        await click("Import statement");
        expect(openTab).toHaveBeenCalledWith("statement-import", {}, "statement-import");
        await click("Transfer");
        await user.click(screen.getByText(/Transfer with/));
        expect(screen.queryByText(/Transfer with/)).toBeNull();
        await click("Find transfers");
        expect(openTab).toHaveBeenCalledWith("find-transfers", {}, "find-transfers");
    });

    it("collapses a removed row and expands it again when the filter clears", async () => {
        seed({ transactions: [tx(1), tx(2)] });
        const { container } = renderUI(<TransactionsPage />);
        const body = container.querySelector("tbody")!;
        Object.defineProperty(body, "clientWidth", { value: 1200 });
        const animate = vi.spyOn(HTMLElement.prototype, "animate");
        const search = screen.getByLabelText("Search description or comment");
        fireEvent.change(search, { target: { value: "tx" } });
        fireEvent.change(search, { target: { value: "tx 1" } });
        expect(body.querySelector(".tx-row-exit")).toHaveTextContent("tx 2");
        expect(animate).toHaveBeenCalledWith(
            [
                expect.objectContaining({ opacity: 1 }),
                expect.objectContaining({ transform: "translateY(0px) scaleY(0)" }),
            ],
            expect.anything(),
        );
        animate.mockClear();
        fireEvent.change(search, { target: { value: "" } });
        expect(body.querySelector(".tx-row-exit")).toBeNull();
        expect(animate).toHaveBeenCalledWith(
            [
                expect.objectContaining({ transform: "translateY(0px) scaleY(0)" }),
                expect.objectContaining({ opacity: 1 }),
            ],
            expect.anything(),
        );
    });

    it("hides and restores selected transactions together from the dock", async () => {
        window.history.replaceState({}, "", "/demo/transactions");
        seed({ transactions: [tx(1), tx(2), tx(3)] });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select transaction 1"));
        expect(screen.queryByRole("button", { name: "FNS receipt" })).toBeNull();
        expect(screen.queryByRole("button", { name: "FNS receipts" })).toBeNull();
        await user.click(screen.getByLabelText("Select transaction 2"));
        await user.click(screen.getByRole("button", { name: "Hide transactions" }));
        expect(screen.getAllByLabelText(/^Select transaction /)).toHaveLength(1);
        expect(screen.getByLabelText("Select transaction 3")).not.toBeChecked();
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Hidden (2)" }));
        await user.keyboard("{Escape}");
        await user.click(screen.getByLabelText("Select transaction 1"));
        await user.click(screen.getByLabelText("Select transaction 2"));
        await user.click(screen.getByLabelText("Select transaction 3"));
        expect(screen.queryByRole("button", { name: "Hide transactions" })).toBeNull();
        expect(screen.queryByRole("button", { name: "Unhide transactions" })).toBeNull();
        expect(useStore.getState().hiddenTx).toHaveLength(2);
        await user.click(screen.getByLabelText("Select transaction 3"));
        await user.click(screen.getByRole("button", { name: "Unhide transactions" }));
        expect(useStore.getState().hiddenTx).toHaveLength(0);
        expect(screen.getAllByLabelText(/^Select transaction /)).toHaveLength(3);
    });

    it("keeps the selection if the bulk request fails", async () => {
        seed({ transactions: [tx(1), tx(2)] });
        vi.mocked(api.bulkTransactions).mockRejectedValueOnce(new Error("offline"));
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select all transactions"));
        await user.click(screen.getByRole("button", { name: "Hide transactions" }));
        await waitFor(() => expect(useStore.getState().toast?.content).toContain("offline"));
        expect(api.bulkTransactions).toHaveBeenCalledWith("hide", [2, 1], [null, null]);
        expect(screen.getByLabelText("Deselect all transactions")).toBeChecked();
    });

    it("deletes the confirmed selection in one request", async () => {
        seed({ transactions: [tx(1), tx(2), tx(3)] });
        vi.mocked(api.bulkTransactions).mockResolvedValueOnce({ affected: 2 });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select transaction 1"));
        await user.click(screen.getByLabelText("Select transaction 2"));
        await user.click(screen.getByRole("button", { name: "Delete transactions" }));
        expect(screen.getByRole("dialog")).toHaveAccessibleName("Delete 2 transactions?");
        await user.click(screen.getByRole("button", { name: "Delete" }));
        expect(api.bulkTransactions).toHaveBeenCalledWith("delete", [2, 1], [null, null]);
        expect(screen.getAllByLabelText(/^Select transaction /)).toHaveLength(1);
        expect(screen.getByText("tx 3")).toBeInTheDocument();
    });

    it("refreshes a partial hidden cache on a transaction link", async () => {
        window.history.replaceState({}, "", "/transactions?transactionId=22");
        seed({ transactions: [tx(1)] });
        const loadHiddenTx = vi.fn().mockImplementation(() =>
            useStore.setState({
                hiddenTx: [tx(5, { hidden: true }), tx(22, { hidden: true })],
            }),
        );
        useStore.setState({ hiddenTx: [tx(5, { hidden: true })], loadHiddenTx });
        renderUI(<TransactionsPage />);
        expect(loadHiddenTx).toHaveBeenCalledOnce();
        expect(await screen.findByText("tx 22")).toBeInTheDocument();
    });

    it("removes the Hide chip when both types of rows are visible", async () => {
        seed({
            transactions: [
                tx(1),
                tx(2, { transferId: "pair", amount: -9000 }),
                tx(3, { transferId: "pair", amount: 9000, accountId: 2 }),
            ],
        });
        const loadHiddenTx = vi.fn();
        useStore.setState({ loadHiddenTx, hiddenTx: null });
        const { user } = renderUI(<TransactionsPage />);
        const button = screen.getByRole("button", { name: "Hide" });
        expect(loadHiddenTx).not.toHaveBeenCalled();
        await user.click(button);
        expect(loadHiddenTx).toHaveBeenCalledOnce();
        expect(screen.getByText("Hidden (…)")).toBeInTheDocument();
        act(() => useStore.setState({ hiddenTx: [tx(4, { hidden: true })] }));
        const hidden = screen.getByRole("checkbox", { name: "Hidden (1)" });
        const transfers = screen.getByRole("checkbox", { name: "Transfers (1)" });
        expect(hidden.querySelector("svg")).not.toBeNull();
        expect(transfers.querySelector("svg")).not.toBeNull();
        await user.click(transfers);
        expect(transfers.querySelector("svg")).toBeNull();
        await user.click(hidden);
        expect(loadHiddenTx).toHaveBeenCalledOnce();
        expect(button).not.toBeInTheDocument();
        await addFilter(user, "Hide");
        expect(screen.getByRole("checkbox", { name: "Hidden (1)" })).not.toBeChecked();
        await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
        await user.click(screen.getByRole("checkbox", { name: "Hidden (1)" }));
        await user.keyboard("{Escape}");
        await addFilter(user, "Amount");
        expect(screen.getByText("1 of 1 shown")).toBeInTheDocument();
    });

    it("reveals a linked transfer even when the regular ledger hides pairs", () => {
        window.history.replaceState({}, "", "/transactions?transactionId=12");
        seed({
            accounts,
            transactions: [
                tx(11, { amount: -300, transferId: "p" }),
                tx(12, { amount: 300, accountId: 2, transferId: "p" }),
            ],
        });
        useStore.setState({ loadHiddenTx: vi.fn() });
        renderUI(<TransactionsPage />);
        expect(screen.getByLabelText("Select transfer p")).toBeInTheDocument();
    });

    it.each([
        [tx(1), tx(2)],
        [tx(1, { amount: 1 }), tx(2, { amount: 2 })],
        [tx(1, { amount: 0 }), tx(2, { amount: 1 })],
        [tx(1, { amount: 0 }), tx(2)],
        [tx(1, { source: "adjustment" }), tx(2, { amount: 1 })],
        [tx(1, { refundIds: [42] }), tx(2, { amount: 1 })],
        [tx(1), tx(2, { amount: 1, refundOfId: 42 })],
        [
            tx(1, { splits: [{ id: 101, categoryId: 2, amount: -1000, comment: "" }] }),
            tx(2, { amount: 1 }),
        ],
    ])("prevents merging ineligible selected rows %#", async (first, second) => {
        seed({ accounts, transactions: [first, second] });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select all transactions"));
        expect(screen.queryByRole("button", { name: "Merge as transfer" })).toBeNull();
    });

    it("closes an open merge dialog if one of its rows becomes hidden", async () => {
        seed({ accounts, transactions: [tx(1), tx(2, { amount: 1000, accountId: 2 })] });
        useStore.setState({ loadHiddenTx: vi.fn(), hiddenTx: [] });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: /^Hidden/ }));
        await user.keyboard("{Escape}");
        await user.click(screen.getByLabelText("Select all transactions"));
        await user.click(screen.getByRole("button", { name: "Merge as transfer" }));
        expect(screen.getByRole("button", { name: "Merge" })).toBeInTheDocument();
        act(() =>
            useStore.setState({
                snapshot: { ...useStore.getState().snapshot!, transactions: [tx(1)] },
                hiddenTx: [tx(2, { amount: 1000, accountId: 2, hidden: true })],
            }),
        );
        await waitFor(() => expect(screen.queryByRole("button", { name: "Merge" })).toBeNull());
        expect(screen.queryByRole("button", { name: "Merge as transfer" })).toBeNull();
    });

    it("distinguishes hidden actions, the count and empty loading progress", async () => {
        seed({ accounts, transactions: [tx(1, { amount: -234 })] });
        const hideTx = vi.fn(),
            unhideTx = vi.fn();
        useStore.setState({
            hideTx,
            unhideTx,
            loadHiddenTx: vi.fn(),
            hiddenTx: [],
            txProgress: { total: 0, loaded: 0 },
        });
        const { user, container } = renderUI(<TransactionsPage />);
        expect(screen.getByRole("status")).toHaveAccessibleName(
            "Loading older transactions: 0 of 0",
        );
        expect(container.querySelector(".money_pos")).toBeNull();
        expect(screen.queryByRole("button", { name: "Hide transaction" })).toBeNull();
        await user.click(screen.getByLabelText("Select transaction 1"));
        const hideButton = screen.getByRole("button", { name: "Hide transaction" });
        expect(container.querySelector(".tx-dock")).toContainElement(hideButton);
        const icon = hideButton.innerHTML;
        expect(screen.queryByText("adjustment")).toBeNull();
        expect(screen.queryByText("transfer")).toBeNull();
        expect(screen.queryByText("hidden", { exact: true })).toBeNull();
        expect(screen.queryByRole("button", { name: /split ·/ })).toBeNull();
        await user.click(hideButton);
        expect(hideTx).toHaveBeenCalledWith(1);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: /^Hidden/ }));
        expect(container.querySelector(".tx-count")).not.toHaveTextContent("hidden");
        act(() => useStore.setState({ hiddenTx: [tx(2, { hidden: true })] }));
        expect(container.querySelector(".tx-count")).toHaveTextContent("1 hidden");
        await user.click(screen.getByLabelText("Select transaction 2"));
        const unhideButton = screen.getByRole("button", { name: "Unhide transaction" });
        expect(container.querySelector(".tx-dock")).toContainElement(unhideButton);
        expect(unhideButton.innerHTML).not.toBe(icon);
        expect(screen.getByText("hidden", { exact: true })).toBeInTheDocument();
        await user.click(unhideButton);
        expect(unhideTx).toHaveBeenCalledWith(2);
    });

    it("cycles numeric and chronological ordering independently and restores the ledger", async () => {
        seed({
            accounts,
            transactions: [
                tx(1, { date: "2025-01-03", amount: 500 }),
                tx(2, { date: "2025-02-01", amount: -200 }),
                tx(3, { date: "2025-03-01", amount: 1200 }),
            ],
        });
        const { user, container } = renderUI(<TransactionsPage />);
        const order = () =>
            Array.from(container.querySelectorAll("[data-transaction-id]"), (row) =>
                Number(row.getAttribute("data-transaction-id")),
            );
        const click = (name: string) => user.click(screen.getByRole("button", { name }));
        expect(order()).toEqual([3, 2, 1]);
        await click("Sort Date ascending");
        expect(order()).toEqual([1, 2, 3]);
        await click("Sort Date descending");
        expect(order()).toEqual([3, 2, 1]);
        await click("Sort Amount ascending");
        expect(order()).toEqual([2, 1, 3]);
        expect(container.querySelectorAll("th[aria-sort]")).toHaveLength(1);
        await click("Sort Amount descending");
        expect(order()).toEqual([3, 1, 2]);
        await click("Clear Amount sort");
        expect(order()).toEqual([3, 2, 1]);
        expect(container.querySelector("th[aria-sort]")).toBeNull();
    });

    it.each([15000000, -15000000])(
        "converts an existing %i transaction from the dock",
        async (amount) => {
            window.history.replaceState({}, "", "/demo/transactions");
            seed({ accounts, transactions: [tx(1, { amount, accountId: 1 })] });
            const { user } = renderUI(<TransactionsPage />);
            await user.click(screen.getByLabelText("Select transaction 1"));
            await user.click(screen.getByRole("button", { name: "Convert to transfer" }));
            const dialog = within(screen.getByRole("dialog"));
            await user.click(
                dialog.getByRole("button", { name: amount > 0 ? /From account/ : /To account/ }),
            );
            await user.click(await screen.findByRole("option", { name: "Savings", hidden: true }));
            await user.click(dialog.getByRole("button", { name: "Create transfer" }));
            await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
            expect(useStore.getState().snapshot!.transactions).toHaveLength(2);
            expect(useStore.getState().snapshot!.transfers).toHaveLength(1);
        },
    );

    it.each([
        { amount: 0 },
        { source: "adjustment" },
        { refundOfId: 2 },
        { amount: -100, refundIds: [2] },
        {
            amount: -100,
            splits: [
                { id: 11, categoryId: 2, amount: -40, comment: "" },
                { id: 12, categoryId: 2, amount: -60, comment: "" },
            ],
        },
    ])("does not offer conversion for %j", async (patch) => {
        seed({ accounts, transactions: [tx(1, patch)] });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select transaction 1"));
        expect(
            screen.queryByRole("button", { name: "Convert to transfer" }),
        ).not.toBeInTheDocument();
    });

    it.each(["x22", "22x"])("ignores malformed receipt ID %s", (value) => {
        window.history.pushState({}, "", `/transactions?transactionId=${value}`);
        try {
            seed({ accounts, transactions: [tx(22, { description: "Visible entry" })] });
            renderUI(<TransactionsPage />);
            expect(screen.getByPlaceholderText("Search description or comment")).toHaveValue("");
            expect(screen.getByText("Visible entry")).toBeInTheDocument();
        } finally {
            window.history.replaceState({}, "", "/");
        }
    });
    it.each(["order#22", "#22x"])(
        "searches %s as a description rather than an exact ID",
        (term) => {
            seed({ accounts, transactions: [tx(1, { description: term })] });
            renderUI(<TransactionsPage />);
            fireEvent.change(screen.getByPlaceholderText("Search description or comment"), {
                target: { value: term },
            });
            expect(screen.getByText(term)).toBeInTheDocument();
        },
    );
    it("opens only the transaction referenced by the adjustment link", () => {
        window.history.pushState({}, "", "/transactions?transactionId=22");
        try {
            seed({
                accounts,
                transactions: [
                    tx(1, { description: "Other entry" }),
                    tx(22, { description: "Linked entry" }),
                ],
            });
            renderUI(<TransactionsPage />);
            expect(screen.getByText("Linked entry")).toBeInTheDocument();
            expect(screen.queryByText("Other entry")).not.toBeInTheDocument();
        } finally {
            window.history.replaceState({}, "", "/");
        }
    });

    it("renders transactions, source tags, totals and progressive loading", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, {
                    description: "Paycheck",
                    amount: 1000,
                    source: "adjustment",
                    date: "2026-03-01",
                }),
                tx(2, {
                    description: "Transfer out",
                    transferId: "11",
                    accountId: 2,
                    date: "2026-03-02",
                }),
            ],
        });
        useStore.setState({ txProgress: { loaded: 2, total: 5 } });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
        expect(screen.getByText("2 transactions")).toBeInTheDocument();
        expect(screen.getByText("Paycheck")).toBeInTheDocument();
        expect(screen.getByText("adjustment")).toBeInTheDocument();
        expect(screen.getByText("transfer")).toBeInTheDocument();
        expect(screen.queryByLabelText("Select transaction 2")).toBeNull();
        expect(screen.queryByRole("button", { name: "Hide transaction" })).toBeNull();
        expect(screen.getByLabelText("Loading older transactions: 2 of 5")).toHaveTextContent(/^$/);
        expect(screen.getAllByText("Savings").length).toBeGreaterThan(0);
    });

    it("drops filtered pairs without losing the remaining selection or merge action", async () => {
        seed({
            accounts,
            transactions: [
                tx(1, { transferId: "a", amount: -100 }),
                tx(2, { transferId: "a", amount: 100, accountId: 2 }),
                tx(3, { amount: -100 }),
                tx(4, { amount: 100, accountId: 2 }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        const toggle = async () => {
            await user.click(screen.getByRole("button", { name: "Hide" }));
            await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
            await user.keyboard("{Escape}");
        };
        await toggle();
        await user.click(screen.getByLabelText("Select all transactions"));
        const merge = () => screen.queryByRole("button", { name: "Merge as transfer" });
        expect(merge()).toBeNull();
        await toggle();
        expect(screen.getByLabelText("Deselect all transactions")).toBeChecked();
        expect(merge()).toBeEnabled();
        await toggle();
        expect(screen.getByLabelText("Select transfer a")).not.toBeChecked();
        expect(screen.getByLabelText("Deselect all transactions")).toBePartiallyChecked();
        await user.click(screen.getByLabelText("Deselect all transactions"));
        await user.click(screen.getByLabelText("Select transfer a"));
        await toggle();
        expect(screen.getByLabelText("Select all transactions")).not.toBeChecked();
        expect(screen.queryByRole("button", { name: "Unmerge" })).toBeNull();
    });

    it("unmerges only complete transfer selections and preserves both legs", async () => {
        window.history.replaceState({}, "", "/demo/transactions");
        seed({
            accounts,
            transactions: [
                tx(1, { transferId: "a", amount: -100 }),
                tx(2, { transferId: "a", amount: 100, accountId: 2 }),
                tx(3, { transferId: "b", amount: -200 }),
                tx(4, { transferId: "b", amount: 200, accountId: 2 }),
                tx(5, { amount: 100 }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (2)" }));
        await user.keyboard("{Escape}");
        await user.click(screen.getByLabelText("Select transfer a"));
        expect(screen.getByRole("button", { name: "Unmerge" })).toBeEnabled();
        expect(screen.queryByRole("button", { name: "Hide transaction" })).toBeNull();
        await user.click(screen.getByLabelText("Select transfer b"));
        await user.click(screen.getByLabelText("Select transaction 5"));
        expect(screen.queryByRole("button", { name: "Unmerge" })).toBeNull();
        expect(screen.queryByRole("button", { name: "Merge as transfer" })).toBeNull();
        await user.click(screen.getByLabelText("Select transaction 5"));
        await user.click(screen.getByRole("button", { name: "Unmerge" }));
        expect(useStore.getState().toast?.title).toBe("Transfers split");
        expect(screen.getAllByLabelText(/^Select transaction /)).toHaveLength(5);
        expect(screen.queryByRole("button", { name: "Unmerge" })).toBeNull();
    });

    it("keeps a failed single unmerge retryable and reports its eventual success", async () => {
        seed({
            accounts,
            transactions: [
                tx(1, { transferId: "a", amount: -100 }),
                tx(2, { transferId: "a", amount: 100, accountId: 2 }),
            ],
        });
        let finish!: () => void;
        const pending = new Promise<void>((resolve) => {
            finish = resolve;
        });
        const splitTransfer = vi.fn().mockRejectedValueOnce("offline").mockReturnValueOnce(pending);
        useStore.setState({ splitTransfer, loadHiddenTx: vi.fn() });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
        await user.keyboard("{Escape}");
        await user.click(screen.getByLabelText("Select transfer a"));
        const button = screen.getByRole("button", { name: "Unmerge" });
        await user.click(button);
        expect(useStore.getState().toast).toMatchObject({
            title: "Unmerge needs attention",
            theme: "danger",
            content: "offline",
        });
        const retry = screen.getByRole("button", { name: "Unmerge" });
        expect(retry).toBeEnabled();
        await user.click(retry);
        expect(screen.queryByRole("button", { name: "Unmerge" })).toBeNull();
        await act(async () => {
            finish();
            await pending;
        });
        expect(splitTransfer.mock.calls).toEqual([[["a"]], [["a"]]]);
        expect(useStore.getState().toast).toMatchObject({
            title: "Transfer split",
            theme: "success",
        });
    });

    it("reloads once and reports a partial failure when unmerging multiple pairs", async () => {
        seed({
            accounts,
            transactions: [
                tx(1, { transferId: "a", amount: -100 }),
                tx(2, { transferId: "a", amount: 100, accountId: 2 }),
                tx(3, { transferId: "b", amount: -200 }),
                tx(4, { transferId: "b", amount: 200, accountId: 2 }),
            ],
        });
        const load = vi.fn().mockResolvedValue(null);
        useStore.setState({ load, loadHiddenTx: vi.fn() });
        vi.mocked(api.splitTransfer)
            .mockResolvedValueOnce({ ok: true })
            .mockRejectedValueOnce(new Error("offline"));
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (2)" }));
        await user.keyboard("{Escape}");
        await user.click(screen.getByLabelText("Select all transactions"));
        await user.click(screen.getByRole("button", { name: "Unmerge" }));
        expect(api.splitTransfer).toHaveBeenCalledTimes(2);
        expect(api.splitTransfer).toHaveBeenCalledWith("a");
        expect(api.splitTransfer).toHaveBeenCalledWith("b");
        expect(load).toHaveBeenCalledOnce();
        expect(useStore.getState().toast).toMatchObject({
            title: "Unmerge needs attention",
            theme: "danger",
            content: "1 of 2 transfers split. Error: offline",
        });
    });

    it("shows and reassigns only the budget leg without a clear option", async () => {
        seed({
            accounts: [accounts[0]!, { ...accounts[1]!, offBudget: true }],
            groups: [...groups, { id: 3, name: "Goals", kind: "goal", sort: 2 }],
            categories: [
                ...categories,
                { id: 5, groupId: 3, name: "Reserve", archived: false, sort: 1 },
            ],
            transactions: [
                tx(1, {
                    description: "To vault",
                    amount: -1000,
                    transferId: "11",
                    accountId: 1,
                    categoryId: 2,
                }),
                tx(2, {
                    description: "Vault credit",
                    amount: 1000,
                    transferId: "11",
                    accountId: 2,
                    categoryId: null,
                }),
            ],
        });
        const change = vi.spyOn(useStore.getState(), "setTxCategory").mockImplementation(() => {});
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
        await user.click(screen.getByRole("button", { name: "Show both transactions" }));
        const outgoing = screen.getByText("To vault").closest<HTMLElement>("tr")!;
        await user.click(within(outgoing).getByText("Food"));
        const goal = await screen.findByRole("option", { name: "Reserve", hidden: true });
        expect(screen.queryByText("Leave uncategorized")).not.toBeInTheDocument();
        await user.click(goal);
        expect(change).toHaveBeenCalledWith(1, 5);
        expect(
            within(screen.getByText("Vault credit").closest<HTMLElement>("tr")!).getByText("—"),
        ).toBeInTheDocument();
    });

    it("shows a neutral category for expanded transfer legs", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, {
                    description: "Transfer out",
                    amount: -1000,
                    categoryId: null,
                    transferId: "11",
                    accountId: 1,
                }),
                tx(2, {
                    description: "Transfer in",
                    amount: 1000,
                    categoryId: null,
                    transferId: "11",
                    accountId: 2,
                }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
        await user.click(screen.getByRole("button", { name: "Show both transactions" }));

        for (const description of ["Transfer out", "Transfer in"]) {
            const row = screen.getByText(description).closest<HTMLElement>("tr")!;
            expect(within(row).getByText("—")).toBeInTheDocument();
            expect(within(row).queryByText("Split")).not.toBeInTheDocument();
            expect(within(row).queryByText("transfer")).toBeNull();
            expect(within(row).queryByRole("button", { name: "Hide transaction" })).toBeNull();
        }
    });

    it("marks a linked refund only on the parent, not the split details", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, { amount: -400 }),
                tx(2, {
                    amount: 400,
                    refundOfId: 1,
                    splits: [{ id: 11, categoryId: 2, amount: 400, comment: "" }],
                }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "split · 1" }));
        expect(screen.getAllByRole("button", { name: "refund" })).toHaveLength(1);
    });

    it("filters by free-text and clears the search", async () => {
        seed({
            transactions: [
                tx(1, { description: "Coffee shop", bankCategory: "Cafe" }),
                tx(2, { description: "Monthly rent", bankCategory: "Housing" }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        const search = screen.getByLabelText("Search description or comment");
        await user.type(search, "housing");
        expect(screen.getByText("Monthly rent")).toBeInTheDocument();
        expect(screen.queryByText("Coffee shop")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Clear search" }));
        expect(screen.getByText("Coffee shop")).toBeInTheDocument();
    });

    it("shows the empty state when filters find no rows", async () => {
        seed({ transactions: [tx(1, { description: "Coffee" })] });
        const { user } = renderUI(<TransactionsPage />);
        await user.type(screen.getByLabelText("Search description or comment"), "missing");
        expect(screen.getByText("Nothing found")).toBeInTheDocument();
    });

    it("combines a date period with account, category and uncategorized filters", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, { description: "Old food", date: "2025-12-01", accountId: 1, categoryId: 2 }),
                tx(2, {
                    description: "New uncategorized",
                    date: "2026-03-01",
                    accountId: 2,
                    categoryId: null,
                }),
                tx(3, { description: "New food", date: "2026-03-02", accountId: 1, categoryId: 2 }),
            ],
        });
        const { container, user } = renderUI(<TransactionsPage />);
        const toolbar = within(container.querySelector<HTMLElement>(".budget-toolbar")!);
        /** Toolbar filters carry their current selection as their label. */
        const pick = async (current: string, option: string) => {
            if (current.startsWith("All "))
                await addFilter(user, current === "All accounts" ? "Account" : "Category");
            else await user.click(toolbar.getByRole("button", { name: current }));
            await user.click(screen.getByRole("option", { name: option, hidden: true }));
        };

        await addFilter(user, "Date");
        fireEvent.change(screen.getByLabelText("From date"), { target: { value: "2025-01-01" } });
        fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2025-12-31" } });
        await user.click(screen.getByRole("button", { name: "Apply dates" }));
        expect(screen.getByText("Old food")).toBeInTheDocument();
        expect(screen.queryByText("New food")).not.toBeInTheDocument();

        await user.click(screen.getByRole("button", { name: "01.01.2025 – 31.12.2025" }));
        await user.click(screen.getByRole("button", { name: "Reset dates" }));
        await pick("All accounts", "Savings");
        expect(screen.getByText("New uncategorized")).toBeInTheDocument();
        expect(screen.queryByText("New food")).not.toBeInTheDocument();

        await pick("All categories", "Uncategorized");
        expect(screen.getByText("New uncategorized")).toBeInTheDocument();
        await pick("Savings", "All accounts");
        expect(screen.getByText("New uncategorized")).toBeInTheDocument();
        expect(screen.queryByText("Old food")).not.toBeInTheDocument();
    });

    it("disables hiding the last visible column", async () => {
        seed({ transactions: [tx(1, { accountId: 1, categoryId: 2 })] });
        const { user } = renderUI(<TransactionsPage />);
        try {
            await user.click(screen.getByRole("button", { name: "Choose columns" }));
            for (const name of [
                "Description",
                "Amount",
                "Currency",
                "Card",
                "Bank category",
                "Account",
                "Category",
                "Comment",
            ]) {
                await user.click(screen.getByRole("option", { name }));
            }
            expect(screen.getByRole("columnheader", { name: "Date" })).toBeInTheDocument();
            expect(screen.getByRole("option", { name: "Date" })).toHaveAttribute(
                "aria-disabled",
                "true",
            );
        } finally {
            localStorage.removeItem("monori.transactions.hiddenColumns.v1");
        }
    });

    it("filters by masked card and effective currency even with hidden columns", async () => {
        seed({
            accounts: [{ ...accounts[0]!, currency: "USD" }],
            transactions: [
                tx(1, { description: "Match", card: "*0012" }),
                tx(2, { description: "Wrong currency", card: "*0012", currency: "EUR" }),
                tx(3, { description: "Wrong card", card: "*3333" }),
            ],
        });
        const { user, unmount } = renderUI(<TransactionsPage />);
        try {
            const gear = screen.getByRole("button", { name: "Choose columns" });
            expect(gear.querySelector(".tx-columns-dot")).toBeNull();
            await user.click(gear);
            const card = screen.getByRole("option", { name: "Card" });
            await user.click(card);
            expect(gear.querySelector(".tx-columns-dot")).not.toBeNull();
            await user.click(card);
            expect(gear.querySelector(".tx-columns-dot")).toBeNull();
            await user.click(card);
            await user.keyboard("{Escape}");
            await addFilter(user, "Card");
            await user.click(screen.getByRole("option", { name: "*0012" }));
            await user.keyboard("{Escape}");
            await addFilter(user, "Currency");
            await user.click(screen.getByRole("option", { name: "USD" }));
            await user.keyboard("{Escape}");
            expect(screen.getByText("Match")).toBeInTheDocument();
            expect(screen.queryByText("Wrong currency")).not.toBeInTheDocument();
            expect(screen.queryByText("Wrong card")).not.toBeInTheDocument();
            unmount();
            const { container } = renderUI(<TransactionsPage />);
            expect(container.querySelectorAll("thead th")).toHaveLength(9);
            expect(container.querySelectorAll("tr.cat-row td")).toHaveLength(9);
            expect(screen.queryByRole("columnheader", { name: "Card" })).not.toBeInTheDocument();
        } finally {
            localStorage.removeItem("monori.transactions.hiddenColumns.v1");
        }
    });

    it("combines multiple accounts and categories without closing each picker", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, { accountId: 1, categoryId: 2 }),
                tx(2, { accountId: 2, categoryId: null }),
                tx(3, {
                    accountId: 3,
                    categoryId: null,
                    splits: [
                        { id: 11, categoryId: 2, amount: -500, comment: "" },
                        { id: 12, categoryId: 3, amount: -500, comment: "" },
                    ],
                }),
                tx(4, { accountId: 1, categoryId: 3 }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        const toggle = async (name: string) => user.click(screen.getByRole("option", { name }));
        await addFilter(user, "Category");
        await toggle("Food");
        expect(screen.getByText("tx 3")).toBeInTheDocument();
        await toggle("Uncategorized");
        expect(screen.getByRole("option", { name: "Food" })).toHaveAttribute(
            "aria-selected",
            "true",
        );
        expect(screen.getByText("3 transactions")).toBeInTheDocument();
        await user.keyboard("{Escape}");
        await addFilter(user, "Account");
        await toggle("Card");
        await toggle("Savings");
        for (const name of ["Savings", "Card"]) {
            const option = screen.getByRole("option", { name });
            expect(option).toHaveAttribute("aria-selected", "true");
            expect(option).toHaveClass("gsel__multi-option");
            expect(option.querySelector("svg")).not.toBeNull();
        }
        expect(
            screen.getByRole("option", { name: "All accounts" }).querySelector("svg"),
        ).toBeNull();
        expect(screen.getByText("2 transactions")).toBeInTheDocument();
        expect(screen.getByText("tx 1")).toBeInTheDocument();
        expect(screen.getByText("tx 2")).toBeInTheDocument();
        await toggle("Card");
        expect(screen.queryByText("tx 1")).toBeNull();
        await toggle("All accounts");
        expect(
            screen.getByRole("option", { name: "All accounts" }).querySelector("svg"),
        ).not.toBeNull();
        expect(screen.getByText("3 transactions")).toBeInTheDocument();
        await user.keyboard("{Escape}");
        await user.click(screen.getByRole("button", { name: "Food +1" }));
        await toggle("All categories");
        expect(screen.getByText("4 transactions")).toBeInTheDocument();
    });

    it("keeps archived account and category selected on legacy rows", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [tx(1, { accountId: 3, categoryId: 3 })],
        });
        renderUI(<TransactionsPage />);
        const row = screen.getByText("tx 1").closest<HTMLElement>("tr")!;
        expect(row).toHaveTextContent("Old card");
        expect(row).toHaveTextContent("Archived");
        expect(row.querySelectorAll<HTMLElement>("button.gsel")).toHaveLength(2);
    });

    it("changes an ordinary row's account and category", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [tx(1, { categoryId: 2, accountId: 1 })],
        });
        const setTxAccount = vi.spyOn(useStore.getState(), "setTxAccount").mockResolvedValue();
        const setTxCategory = vi.spyOn(useStore.getState(), "setTxCategory").mockResolvedValue();
        const { user } = renderUI(<TransactionsPage />);
        const row = screen.getByText("tx 1").closest<HTMLElement>("tr")!;
        const selects = row.querySelectorAll<HTMLElement>("button.gsel");
        await user.click(selects[0]!);
        fireEvent.click(screen.getByRole("option", { name: "Savings", hidden: true }));
        await waitFor(() => expect(setTxAccount).toHaveBeenCalledWith(1, 2));
        await user.click(selects[1]!);
        fireEvent.click(screen.getByRole("option", { name: "Food", hidden: true }));
        await waitFor(() => expect(setTxCategory).toHaveBeenCalledWith(1, 2));
    });

    it("offers expense categories for a positive refund", async () => {
        seed({
            accounts,
            groups: [...groups, { id: 4, name: "Income", kind: "income", sort: 2 }],
            categories: [
                ...categories,
                { id: 4, groupId: 4, name: "Salary", archived: false, sort: 1 },
            ],
            transactions: [
                tx(1, { amount: -10000, refundIds: [2] }),
                tx(2, {
                    amount: 2400,
                    categoryId: 2,
                    accountId: 1,
                    refundOfId: 1,
                }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        const row = screen.getByText("tx 2").closest<HTMLElement>("tr")!;
        const categorySelect = row.querySelectorAll<HTMLElement>("button.gsel")[1]!;

        await user.click(categorySelect);

        const food = screen.getByRole("option", { name: "Food", hidden: true });
        const dropdown = food.closest<HTMLElement>(".gsel__drop")!;
        expect(food).toBeInTheDocument();
        expect(
            within(dropdown).queryByRole("option", { name: "Salary", hidden: true }),
        ).not.toBeInTheDocument();
        expect(
            within(dropdown).queryByRole("option", { name: "Leave uncategorized", hidden: true }),
        ).not.toBeInTheDocument();
        await user.click(categorySelect);
        await waitFor(() => expect(food).not.toBeInTheDocument());
    });

    it.each([-100, 0])(
        "filters categories and hides refund actions for an amount of %i",
        async (amount) => {
            seed({ accounts, transactions: [tx(1, { amount, categoryId: null, refundIds: [] })] });
            const { user } = renderUI(<TransactionsPage />);
            const row = screen.getByText("tx 1").closest<HTMLElement>("tr")!;
            await user.click(row.querySelectorAll<HTMLElement>("button.gsel")[1]!);
            expect(await screen.findByRole("option", { name: "Groceries" })).toBeVisible();
            expect(Boolean(screen.queryByRole("option", { name: "Salary" }))).toBe(amount === 0);
            await user.keyboard("{Escape}");
            await user.click(within(row).getByRole("checkbox"));
            expect(screen.queryByRole("button", { name: /refund/i })).toBeNull();
        },
    );

    it("treats a null refund link as ordinary income in the picker and dock", async () => {
        seed({
            accounts,
            transactions: [tx(1, { amount: 2400, refundOfId: null, categoryId: null })],
        });
        const { user } = renderUI(<TransactionsPage />);
        const row = screen.getByText("tx 1").closest<HTMLElement>("tr")!;
        await user.click(row.querySelectorAll<HTMLElement>("button.gsel")[1]!);
        expect(await screen.findByRole("option", { name: "Salary" })).toBeInTheDocument();
        expect(screen.queryByRole("option", { name: "Groceries" })).toBeNull();
        await user.keyboard("{Escape}");
        await user.click(within(row).getByRole("checkbox"));
        expect(screen.getByRole("button", { name: "Mark as refund" })).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Unlink refund" })).toBeNull();
    });

    it("opens and removes refund links from the dock", async () => {
        seed({ transactions: [tx(1, { amount: -10000 }), tx(2, { amount: 2400 })] });
        const { user, unmount } = renderUI(<TransactionsPage />);
        let row = screen.getByText("tx 2").closest<HTMLElement>("tr")!;
        await user.click(within(row).getByRole("checkbox"));
        fireEvent.click(screen.getByRole("button", { name: "Mark as refund" }));
        expect(
            await screen.findByText("Mark as refund", { selector: ".mantine-Modal-title" }),
        ).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Cancel" }));
        await waitFor(() =>
            expect(screen.queryByRole("dialog", { name: "Mark as refund" })).toBeNull(),
        );
        expect(screen.queryByRole("button", { name: "Link refund" })).toBeNull();
        unmount();

        seed({
            transactions: [
                tx(1, { amount: -10000, refundIds: [2] }),
                tx(2, { amount: 2400, refundOfId: 1 }),
            ],
        });
        const unlink = vi.spyOn(useStore.getState(), "unlinkRefund").mockResolvedValue();
        const scrollIntoView = vi.fn();
        const rendered = renderUI(<TransactionsPage />);
        vi.spyOn(document, "querySelector").mockImplementation((selector) =>
            selector.startsWith("[data-transaction-id=")
                ? ({ scrollIntoView } as unknown as Element)
                : null,
        );
        expect(screen.getByText("refunded · 24,00 ₽")).toBeInTheDocument();
        await rendered.user.click(screen.getByRole("button", { name: "refunded · 24,00 ₽" }));
        expect(scrollIntoView).toHaveBeenCalled();
        row = screen.getByText("tx 2").closest<HTMLElement>("tr")!;
        await rendered.user.click(within(row).getByRole("button", { name: "refund" }));
        expect(scrollIntoView).toHaveBeenCalledTimes(2);
        await rendered.user.click(within(row).getByRole("checkbox"));
        expect(screen.getByRole("button", { name: "Change refund link" })).toBeInTheDocument();
        fireEvent.click(screen.getByRole("button", { name: "Unlink refund" }));
        expect(unlink).toHaveBeenCalledWith(2);
    });

    it("totals five refunds across filtered, hidden and unloaded transactions", async () => {
        seed({
            transactions: [
                tx(1, {
                    amount: -5000000,
                    description: "Purchase",
                    refundIds: [2, 3, 4, 5, 6],
                    refundAmounts: { 2: 1000000, 3: 1000000, 4: 1000000, 5: 1000000, 6: 1000000 },
                }),
                tx(2, { amount: 1000000, refundOfId: 1 }),
                tx(3, { amount: 1000000, refundOfId: 1 }),
                tx(7, { amount: -5000000, description: "Unrelated purchase" }),
                tx(8, { amount: 1230000 }),
            ],
        });
        useStore.setState({ hiddenTx: [tx(4, { amount: 1000000, refundOfId: 1, hidden: true })] });
        const { user } = renderUI(<TransactionsPage />);
        const refunded = () => screen.getAllByRole("button", { name: /refunded/ });
        expect(refunded()).toHaveLength(1);
        expect(refunded()[0]?.textContent).toBe("refunded · 50\u00a0000,00 ₽");
        await user.type(screen.getByPlaceholderText("Search description or comment"), "Purchase");
        expect(screen.queryByText("tx 2")).not.toBeInTheDocument();
        expect(refunded()).toHaveLength(1);
        expect(refunded()[0]?.textContent).toBe("refunded · 50\u00a0000,00 ₽");
    });

    it.each([undefined, {}])(
        "keeps a finite refunded total when an unloaded refund has no amount metadata: %s",
        (refundAmounts) => {
            seed({
                transactions: [
                    tx(1, {
                        amount: -10000,
                        refundIds: [2, 3],
                        ...(refundAmounts === undefined ? {} : { refundAmounts }),
                    }),
                    tx(2, { amount: 2400, refundOfId: 1 }),
                ],
            });
            renderUI(<TransactionsPage />);
            expect(screen.getByRole("button", { name: "refunded · 24,00 ₽" })).toBeInTheDocument();
        },
    );

    it("updates partial totals after edits, relinking, hiding, unlinking and deletion", async () => {
        window.history.replaceState({}, "", "/demo/transactions");
        seed({
            transactions: [
                tx(1, { amount: -10000, refundIds: [3, 4], refundAmounts: { 3: 2400, 4: 1000 } }),
                tx(2, { amount: -10000 }),
                tx(3, { amount: 2400, refundOfId: 1 }),
                tx(4, { amount: 1000, refundOfId: 1 }),
            ],
        });
        renderUI(<TransactionsPage />);
        const purchase = (id: number) =>
            within(screen.getByText(`tx ${id}`).closest<HTMLElement>("tr")!);
        expect(purchase(1).getByRole("button", { name: "refunded · 34,00 ₽" })).toBeInTheDocument();
        await act(() => useStore.getState().updateTransaction(3, { amount: 3000 }));
        expect(purchase(1).getByRole("button", { name: "refunded · 40,00 ₽" })).toBeInTheDocument();
        await act(() => useStore.getState().linkRefund(3, 2));
        expect(purchase(1).getByRole("button", { name: "refunded · 10,00 ₽" })).toBeInTheDocument();
        expect(purchase(2).getByRole("button", { name: "refunded · 30,00 ₽" })).toBeInTheDocument();
        act(() => useStore.getState().hideTx(3));
        expect(purchase(2).getByRole("button", { name: "refunded · 30,00 ₽" })).toBeInTheDocument();
        act(() => useStore.getState().unhideTx(3));
        await act(() => useStore.getState().unlinkRefund(3));
        expect(purchase(2).queryByRole("button", { name: /refunded/ })).not.toBeInTheDocument();
        await act(() => useStore.getState().deleteTransaction(4));
        expect(screen.queryByRole("button", { name: /refunded/ })).not.toBeInTheDocument();
    });

    it("jumps back to the first virtual row from a scrolled refund", async () => {
        vi.stubGlobal("scrollY", 3700);
        vi.stubGlobal("innerHeight", 800);
        vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (
            this: HTMLElement,
        ) {
            if (this.tagName === "TBODY")
                return DOMRect.fromRect({ y: 500 - window.scrollY, height: 4040 });
            if (this.matches("tr.cat-row")) return DOMRect.fromRect({ height: 40 });
            return DOMRect.fromRect({ width: 1200, height: 900 });
        });
        seed({
            transactions: [
                tx(1, { amount: 2400, refundOfId: 101 }),
                ...Array.from({ length: 99 }, (_, index) => tx(index + 2)),
                tx(101, { amount: -10000, refundIds: [1] }),
            ],
        });
        const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
        const { user } = renderUI(<TransactionsPage />);
        fireEvent.scroll(window);
        await screen.findByText("tx 1");
        expect(screen.queryByText("tx 101")).toBeNull();
        await user.click(screen.getByRole("button", { name: "refund" }));
        expect(scroll).toHaveBeenCalledWith({ top: 100, behavior: "smooth" });
    });

    it("reveals an off-screen purchase when its refund badge is clicked", async () => {
        vi.stubGlobal("scrollY", 0);
        vi.stubGlobal("innerHeight", 800);
        vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (
            this: HTMLElement,
        ) {
            if (this.tagName === "TBODY")
                return DOMRect.fromRect({ y: 100 - window.scrollY, height: 4040 });
            if (this.matches("tr.cat-row")) return DOMRect.fromRect({ height: 40 });
            return DOMRect.fromRect({ width: 1200, height: 900 });
        });
        seed({
            transactions: [
                tx(1, { amount: -10000, refundIds: [101] }),
                ...Array.from({ length: 99 }, (_, index) => tx(index + 2)),
                tx(101, { amount: 2400, refundOfId: 1 }),
            ],
        });
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
        const { user } = renderUI(<TransactionsPage />);
        expect(screen.queryByText("tx 1")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "refund" }));
        expect(scrollTo).toHaveBeenCalledWith({ top: 3700, behavior: "smooth" });
        vi.stubGlobal("scrollY", 3700);
        fireEvent.scroll(window);
        expect(await screen.findByText("tx 1")).toBeInTheDocument();
    });

    it("reveals an off-screen refund when the refunded amount is clicked", async () => {
        vi.stubGlobal("scrollY", 0);
        vi.stubGlobal("innerHeight", 800);
        vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (
            this: HTMLElement,
        ) {
            if (this.tagName === "TBODY")
                return DOMRect.fromRect({ y: 100 - window.scrollY, height: 4040 });
            if (this.matches("tr.cat-row")) return DOMRect.fromRect({ height: 40 });
            return DOMRect.fromRect({ width: 1200, height: 900 });
        });
        seed({
            transactions: [
                tx(1, { amount: 2400, refundOfId: 101 }),
                ...Array.from({ length: 99 }, (_, index) => tx(index + 2)),
                tx(101, { amount: -10000, refundIds: [1] }),
            ],
        });
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
        const { user } = renderUI(<TransactionsPage />);
        expect(screen.queryByText("tx 1")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "refunded · 24,00 ₽" }));
        expect(scrollTo).toHaveBeenCalledWith({ top: 3700, behavior: "smooth" });
        vi.stubGlobal("scrollY", 3700);
        fireEvent.scroll(window);
        expect(await screen.findByText("tx 1")).toBeInTheDocument();
    });

    it("keeps hidden refunds excluded until the user shows hidden transactions", async () => {
        window.history.replaceState({}, "", "/demo/transactions");
        seed({
            transactions: [tx(1, { amount: -10000, refundIds: [2], refundAmounts: { 2: 2400 } })],
        });
        useStore.setState({ hiddenTx: [tx(2, { amount: 2400, refundOfId: 1, hidden: true })] });
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
        const scrollIntoView = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "refunded · 24,00 ₽" }));
        expect(useStore.getState().toast?.title).toBe(
            "Linked transaction is hidden by the current filters",
        );
        expect(screen.queryByText("tx 2")).not.toBeInTheDocument();
        expect(scrollTo).not.toHaveBeenCalled();
        expect(scrollIntoView).not.toHaveBeenCalled();
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: /^Hidden/ }));
        const refundRow = screen.getByText("tx 2").closest<HTMLElement>("tr")!;
        await user.click(screen.getByRole("button", { name: "refunded · 24,00 ₽" }));
        expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "center" });
        expect(scrollIntoView.mock.contexts.at(-1)).toBe(refundRow);
    });

    it("explains when a linked purchase is outside the visible ledger", async () => {
        seed({ transactions: [tx(2, { amount: 2400, refundOfId: 1 })] });
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "refund" }));
        expect(useStore.getState().toast?.title).toBe(
            "Linked transaction is hidden by the current filters",
        );
        expect(scrollTo).not.toHaveBeenCalled();
    });

    it("reports a failed unlink and runs the hide action", async () => {
        seed({ transactions: [tx(1, { amount: 2400, refundOfId: 2 })] });
        vi.spyOn(useStore.getState(), "unlinkRefund").mockRejectedValue("offline");
        const hide = vi.spyOn(useStore.getState(), "hideTx").mockResolvedValue();
        const { user } = renderUI(<TransactionsPage />);
        const row = screen.getByText("tx 1").closest<HTMLElement>("tr")!;

        await user.click(within(row).getByRole("checkbox"));
        fireEvent.click(screen.getByRole("button", { name: "Unlink refund" }));
        await waitFor(() =>
            expect(useStore.getState().toast?.title).toBe("Failed to unlink refund"),
        );

        fireEvent.click(screen.getByRole("button", { name: "Hide transaction" }));
        expect(hide).toHaveBeenCalledWith(1);
    });

    it("keeps transactions selected when the split batch exceeds the tab limit", async () => {
        seed({ transactions: [tx(1), tx(2)] });
        for (let i = 0; i < 6; i++) useStore.getState().openTab("tx-new");
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select transaction 1"));
        await user.click(screen.getByLabelText("Select transaction 2"));
        await user.click(screen.getByRole("button", { name: "Split transactions" }));
        expect(useStore.getState().toast?.title).toBe("Tab limit reached");
        expect(screen.getByLabelText("Select transaction 1")).toBeChecked();
        expect(screen.getByLabelText("Select transaction 2")).toBeChecked();
    });

    it("opens split tabs in table order, expanding only the first", async () => {
        seed({
            transactions: [
                tx(1, { amount: -5 }),
                tx(2, { amount: -1_000 }),
                tx(3, { amount: 100 }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Sort Amount ascending" }));
        await user.click(screen.getByLabelText("Select transaction 1"));
        await user.click(screen.getByLabelText("Select transaction 2"));
        await user.click(screen.getByRole("button", { name: "Split transactions" }));
        expect(useStore.getState().tabs.map((t) => t.props)).toEqual([
            { transactionId: 2, collapsed: false },
            { transactionId: 1, collapsed: true },
        ]);
    });

    it("offers import and transfer controls and hides transfer with one active account", () => {
        seed({ accounts, transactions: [] });
        const { unmount } = renderUI(<TransactionsPage />);
        expect(screen.getByRole("button", { name: "Import statement" })).toBeEnabled();
        expect(screen.getByRole("button", { name: "Transfer" })).toBeEnabled();
        unmount();
        seed({ accounts: [accounts[0]!], transactions: [] });
        renderUI(<TransactionsPage />);
        expect(screen.queryByRole("button", { name: "Transfer" })).toBeNull();
    });

    it("opens amount range filter dropdown", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, { description: "Cheap item", amount: -50_00, date: "2026-03-01" }),
                tx(2, { description: "Mid item", amount: -500_00, date: "2026-03-02" }),
                tx(3, { description: "Expensive item", amount: -5000_00, date: "2026-03-03" }),
            ],
        });
        const { user, container } = renderUI(<TransactionsPage />);
        expect(screen.getByText("3 transactions")).toBeInTheDocument();
        const toolbar = container.querySelector<HTMLElement>(".budget-toolbar")!;
        expect(within(toolbar).getByRole("button", { name: "Add filter" })).toBeVisible();
        await addFilter(user, "Amount");
        expect(screen.getAllByRole("slider")).toHaveLength(2);
    });

    it("shows hidden rows when the toggle is active", async () => {
        resetStore();
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                {
                    id: 1,
                    date: "2026-03-01T00:00:00",
                    amount: -1000,
                    description: "Visible",
                    bankCategory: "",
                    mcc: "",
                    categoryId: 2,
                    accountId: 1,
                    transferId: null,
                    comment: "",
                    source: "manual",
                    hidden: false,
                },
                {
                    id: 2,
                    date: "2026-03-02T00:00:00",
                    amount: -1000,
                    description: "Hidden tx",
                    bankCategory: "",
                    mcc: "",
                    categoryId: 2,
                    accountId: 1,
                    transferId: null,
                    comment: "",
                    source: "manual",
                    hidden: true,
                },
            ],
        });
        useStore.setState({ hiddenTx: [] });
        const { user } = renderUI(<TransactionsPage />);
        expect(screen.getByText("Visible")).toBeInTheDocument();
        const hiddenRowEl = screen.queryByText("Hidden tx");
        expect(hiddenRowEl).toBeNull();

        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: /^Hidden/ }));

        expect(screen.getByText("Visible")).toBeInTheDocument();
        expect(screen.getByText("Hidden tx")).toBeInTheDocument();
        expect(screen.getByRole("checkbox", { name: "Hidden (1)" })).not.toBeChecked();
    });

    it("expands a split transaction and shows its parts", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, {
                    description: "Split purchase",
                    splits: [
                        { id: 10, categoryId: 2, amount: -500_00, comment: "" },
                        { id: 11, categoryId: 3, amount: -300_00, comment: "" },
                    ],
                    date: "2026-03-01",
                }),
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        const toggle = screen.getByRole("button", { name: /split · 2/i });
        expect(toggle.closest("td")?.firstElementChild).toBe(toggle);
        expect(toggle).toHaveAttribute("aria-expanded", "false");
        await user.click(toggle);
        expect(toggle).toHaveAttribute("aria-expanded", "true");

        const rows = screen.getAllByRole("row").filter((r) => r.classList.contains("cat-row"));
        const parts = rows.filter((r) => r.classList.contains("tx-row_leg"));
        expect(parts).toHaveLength(2);
        const parentRow = parts[0];
        expect(parentRow).toBeInTheDocument();
        expect(parentRow).toHaveTextContent("Food");
        expect(within(parentRow!).queryByRole("checkbox")).toBeNull();
    });

    it("renders an uncategorized transaction and allows clearing the category", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, { description: "Mystery charge", categoryId: null, date: "2026-03-01" }),
            ],
        });
        const setTxCategory = vi.spyOn(useStore.getState(), "setTxCategory").mockResolvedValue();
        const { user } = renderUI(<TransactionsPage />);
        const row = screen.getByText("Mystery charge").closest<HTMLElement>("tr")!;
        const selects = row.querySelectorAll<HTMLElement>("button.gsel");
        await user.click(selects[1]!);
        await user.click(screen.getByRole("option", { name: "Leave uncategorized", hidden: true }));
        await waitFor(() => expect(setTxCategory).toHaveBeenCalledWith(1, null));
    });

    it("shows bank category in the ledger column", () => {
        seed({
            transactions: [
                tx(1, {
                    description: "Purchase",
                    bankCategory: "Retail Shopping",
                    date: "2026-03-01",
                }),
            ],
        });
        renderUI(<TransactionsPage />);
        expect(screen.getByText("Retail Shopping")).toBeInTheDocument();
    });

    it("shows the split indicator on a split transaction row", () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                tx(1, {
                    description: "Split purchase",
                    splits: [{ id: 10, categoryId: 2, amount: -500_00, comment: "" }],
                    date: "2026-03-01",
                }),
            ],
        });
        renderUI(<TransactionsPage />);
        expect(screen.getByRole("button", { name: /split · 1/i })).toBeInTheDocument();
    });

    it("renders transactions with correct date formatting", () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                {
                    id: 1,
                    date: "2026-03-01T00:00:00",
                    amount: -1000,
                    description: "First",
                    bankCategory: "",
                    mcc: "",
                    categoryId: 2,
                    accountId: 1,
                    transferId: null,
                    comment: "",
                    source: "manual",
                },
                {
                    id: 2,
                    date: "2026-02-01T00:00:00",
                    amount: -1000,
                    description: "Second",
                    bankCategory: "",
                    mcc: "",
                    categoryId: 2,
                    accountId: 1,
                    transferId: null,
                    comment: "",
                    source: "manual",
                },
            ],
        });
        renderUI(<TransactionsPage />);
        expect(screen.getByText("First")).toBeInTheDocument();
        expect(screen.getByText("Second")).toBeInTheDocument();
    });

    it("renders income transactions with money_pos class", () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [tx(1, { description: "Income", amount: 5000_00, date: "2026-03-01" })],
        });
        renderUI(<TransactionsPage />);
        const row = screen.getByText("Income").closest<HTMLElement>("tr")!;
        const moneyEl = row.querySelector<HTMLElement>(".money")!;
        expect(moneyEl).toHaveClass("money_pos");
    });

    it("shows zero-amount rows without crashing", () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [tx(1, { description: "Zero item", amount: 0, date: "2026-03-01" })],
        });
        renderUI(<TransactionsPage />);
        expect(screen.getByText("Zero item")).toBeInTheDocument();
        expect(within(screen.getByRole("table")).getByText("0,00 ₽")).toBeInTheDocument();
    });

    it.each([
        [1000, "Salary", "Food"],
        [-1000, "Food", "Salary"],
    ] as const)(
        "filters category choices and search for amount %i",
        async (amount, allowed, forbidden) => {
            seed({
                accounts,
                groups: [
                    { id: 1, name: "Income", kind: "income", sort: 1 },
                    { id: 2, name: "Spending", kind: "expense", sort: 2 },
                ],
                categories: [
                    { id: 1, groupId: 1, name: "Salary", archived: false },
                    { id: 2, groupId: 2, name: "Food", archived: false },
                ],
                transactions: [
                    tx(1, {
                        description: "Income tx",
                        amount,
                        categoryId: amount > 0 ? 2 : 1,
                        date: "2026-03-01",
                    }),
                ],
            });
            const { user } = renderUI(<TransactionsPage />);
            const row = screen.getByText("Income tx").closest<HTMLElement>("tr")!;
            const selects = row.querySelectorAll<HTMLElement>("button.gsel");

            expect(selects[1]).toHaveTextContent(forbidden);
            await user.click(selects[1]!);

            const option = screen.getByRole("option", { name: allowed, hidden: true });
            const dropdown = within(option.closest<HTMLElement>(".gsel__drop")!);
            const wrong = () => dropdown.queryByRole("option", { name: forbidden, hidden: true });
            expect(wrong()).not.toBeInTheDocument();
            await user.type(dropdown.getByPlaceholderText("Search"), forbidden);
            expect(wrong()).not.toBeInTheDocument();
        },
    );

    it("shows the back-to-top button after scrolling", async () => {
        seed({ transactions: [tx(1, { description: "Item", date: "2026-03-01" })] });
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
        const { user } = renderUI(<TransactionsPage />);
        expect(screen.queryByRole("button", { name: "Back to top" })).not.toBeInTheDocument();
        Object.defineProperty(window, "scrollY", { configurable: true, value: 2_000 });
        fireEvent.scroll(window);
        const button = await screen.findByRole("button", { name: "Back to top" });
        await user.click(button);
        expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: "smooth" });
    });

    it("renders a transfer as a single merged row with no per-row action menu", async () => {
        seed({
            accounts,
            groups,
            categories,
            transactions: [
                {
                    id: 1,
                    date: "2026-03-01T00:00:00",
                    amount: -1000,
                    description: "Out",
                    bankCategory: "",
                    mcc: "",
                    categoryId: 2,
                    accountId: 1,
                    transferId: "55",
                    comment: "",
                    source: "manual",
                },
                {
                    id: 2,
                    date: "2026-03-01T00:00:00",
                    amount: 1000,
                    description: "In",
                    bankCategory: "",
                    mcc: "",
                    categoryId: 2,
                    accountId: 2,
                    transferId: "55",
                    comment: "",
                    source: "manual",
                },
            ],
        });
        const { user } = renderUI(<TransactionsPage />);
        expect(document.querySelector(".tx-row_transfer")).toBeNull();
        await user.click(screen.getByRole("button", { name: "Hide" }));
        await user.click(screen.getByRole("checkbox", { name: "Transfers (1)" }));
        expect(
            screen.getByText("Transfer", { selector: "span.tx-transfer__label" }),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole("button", { name: "Transaction actions" }),
        ).not.toBeInTheDocument();
    });

    it("keeps archived filters clearable and rejects invalid calendar days", async () => {
        window.history.replaceState(
            {},
            "",
            "/transactions?hidden=0&transfers=0&account=3&source=mail&from=2026-02-30&to=2026-02-30",
        );
        seed({
            accounts: [accounts[0]!, accounts[2]!],
            transactions: [tx(1, { accountId: 3 }), tx(2)],
        });
        const { user } = renderUI(<TransactionsPage />);
        expect(screen.getByText("tx 1")).toBeVisible();
        expect(location.search).toContain("source=mail");
        expect(location.search).not.toContain("from=");
        await user.click(screen.getAllByText("Old card", { selector: "button *" })[0]!);
        await user.click(screen.getByText("All accounts"));
        expect(screen.getByText("tx 2")).toBeVisible();
    });
    it("deletes a complete transfer by identity", async () => {
        window.history.replaceState({}, "", "/transactions?transfers=1");
        seed({
            accounts,
            transactions: [
                tx(1, { transferId: "p", amount: -1000 }),
                tx(2, { transferId: "p", accountId: 2, amount: 1000 }),
            ],
        });
        const remove = vi.fn().mockResolvedValue(undefined);
        useStore.setState({ deleteTransferWithLegs: remove });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select all transactions"));
        expect(screen.queryByRole("button", { name: "Convert to transfer" })).toBeNull();
        await user.click(screen.getByRole("button", { name: "Delete both transactions" }));
        await user.click(screen.getByRole("button", { name: "Delete" }));
        expect(remove).toHaveBeenCalledWith("p");
    });
    it("closes stale confirmations after a short count and reports a failed reload", async () => {
        seed({ transactions: [tx(1), tx(2), tx(3), tx(4)] });
        vi.mocked(api.bulkTransactions).mockResolvedValueOnce({ affected: 3 });
        const load = vi.fn().mockResolvedValue("offline");
        useStore.setState({ load });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByLabelText("Select all transactions"));
        const remove = screen.getByRole("button", { name: "Delete transactions" });
        await user.click(remove);
        expect(screen.getByText("and 1 more")).toBeVisible();
        await user.keyboard("{Escape}");
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        await user.click(remove);
        await user.click(screen.getByRole("button", { name: "Delete" }));
        await waitFor(() => expect(useStore.getState().toast?.content).toContain("offline"));
        expect(load).toHaveBeenCalledWith({ preserveView: true });
        expect(screen.queryByRole("dialog")).toBeNull();
    });
    it("reloads before restoring into a partial ledger", async () => {
        const snapshot = seed({ transactions: [tx(1)] });
        useStore.setState({ snapshot: { ...snapshot, transactionsTotal: 3 } });
        const load = vi.fn().mockResolvedValue(null);
        useStore.setState({ hiddenTx: [tx(4), tx(5)], load });
        vi.mocked(api.bulkTransactions).mockResolvedValue({ affected: 2 });
        await useStore.getState().bulkTransactions("unhide", [4, 5], [null, null]);
        expect(load).toHaveBeenCalledWith({ preserveView: true });
        expect(useStore.getState().snapshot?.transactions).toHaveLength(1);
        load.mockResolvedValue("offline");
        await expect(
            useStore.getState().bulkTransactions("unhide", [4, 5], [null, null]),
        ).rejects.toThrow("refresh failed");
    });
    it("reconciles a partial response and does not apply an optimistic delete", async () => {
        seed({ transactions: [tx(1), tx(2)] });
        useStore.setState({ load: vi.fn().mockResolvedValue(null) });
        vi.mocked(api.bulkTransactions).mockResolvedValueOnce({ affected: 1 });
        await expect(
            useStore.getState().bulkTransactions("delete", [1, 2], [null, null]),
        ).rejects.toThrow("Updated 1 of 2");
        expect(useStore.getState().snapshot?.transactions).toHaveLength(2);
    });
    it("removes a mixed transfer selection and moves hidden rows when totals are absent", async () => {
        const snapshot = seed({
            transactions: [tx(1), tx(2), tx(3), tx(6, { refundIds: [3] })],
            transfers: [{ id: "p", outTxId: 1, inTxId: 2, note: "", origin: "manual" }],
        });
        delete snapshot.transactionsTotal;
        useStore.setState({ snapshot, hiddenTx: [tx(4, { hidden: true })] });
        vi.mocked(api.bulkTransactions)
            .mockResolvedValueOnce({ affected: 1 })
            .mockResolvedValueOnce({ affected: 3 });
        await useStore.getState().bulkTransactions("unhide", [4], [null]);
        expect(useStore.getState().snapshot?.transactionsTotal).toBe(5);
        await useStore.getState().bulkTransactions("delete", [1, 2, 3], ["p", "p", null]);
        expect(useStore.getState().snapshot?.transfers).toEqual([]);
        expect(
            useStore.getState().snapshot?.transactions.find((t) => t.id === 6)?.refundIds,
        ).toEqual([]);
    });
    it("labels unknown accounts in old links", () => {
        window.history.replaceState({}, "", "/transactions?account=12345");
        seed({ accounts });
        renderUI(<TransactionsPage />);
        expect(screen.getByText("Account #12345")).toBeVisible();
    });
    it("confirms one hidden deletion and labels an empty description", async () => {
        window.history.replaceState({}, "", "/transactions?hidden=1");
        seed({ accounts, transactions: [] });
        useStore.setState({
            hiddenTx: [tx(5, { hidden: true, description: "" })],
            loadHiddenTx: vi.fn().mockResolvedValue(undefined),
        });
        vi.mocked(api.bulkTransactions).mockResolvedValueOnce({ affected: 1 });
        const { user } = renderUI(<TransactionsPage />);
        fireEvent.click(screen.getByLabelText("Select transaction 5"));
        await user.click(screen.getByRole("button", { name: "Delete transaction" }));
        expect(screen.getByRole("dialog")).toHaveAccessibleName("Delete 1 transaction?");
        await user.click(screen.getByRole("button", { name: "Delete" }));
        await waitFor(() => expect(useStore.getState().toast?.title).toBe("1 transaction deleted"));
    });
    it("offers delete in the dock instead of a row menu", async () => {
        seed({ transactions: [tx(1)] });
        const { user } = renderUI(<TransactionsPage />);
        expect(screen.queryByRole("button", { name: "Transaction actions" })).toBeNull();
        await user.click(screen.getByLabelText("Select transaction 1"));
        await user.click(screen.getByRole("button", { name: "Delete transaction" }));
        expect(screen.getByRole("dialog")).toBeVisible();
        await user.keyboard("{Escape}");
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    });
});

it("renders and selects a native window without requesting the history", async () => {
    resetStore();
    window.history.replaceState({}, "", "/transactions?sort=Amount&direction=ascending&category=2");
    const rows = Array.from({ length: 500 }, (_, i) => ({
        ...tx(i + 1),
        amount: -(i + 1),
        accountAmount: -(i + 1),
        baseAmount: -2 * (i + 1),
        currency: i === 0 ? "" : "RUB",
        card: "Visa",
        hidden: false,
        splits: [],
        refundIds: [],
        refundAmounts: {},
    }));
    const ledger = new Ledger(rows);
    const state = seed({
        baseCurrency: "USD",
        accounts: [{ ...accounts[0]!, currency: "RUB" }],
        transactions: [],
    });
    useStore.setState({ snapshot: nativeSnapshot(state, ledger, 500) });
    const full = vi.spyOn(ledger, "window");
    const lookup = vi.spyOn(ledger, "lookup");
    renderUI(<TransactionsPage />);
    const summary = screen.getByLabelText("Transaction summary");
    expect(summary).toHaveTextContent("Count 500Sum -2 505,00 $");
    fireEvent.click(screen.getByLabelText("Select transaction 500"));
    expect(screen.getByLabelText("Select transaction 500")).toBeChecked();
    expect(summary).toHaveTextContent("Selected 1Sum -10,00 $");
    const before = lookup.mock.calls.length;
    fireEvent.keyDown(document, { key: "a", ctrlKey: true });
    expect(screen.getByLabelText("Deselect all transactions")).toBeChecked();
    expect(summary).toHaveTextContent("Selected 500Sum -2 505,00 $");
    expect(lookup.mock.calls.length).toBe(before);
    expect(lookup.mock.calls.length).toBeLessThan(150);
    expect(full).not.toHaveBeenCalled();
    vi.mocked(api.bulkTransactions).mockRejectedValueOnce(new Error("offline"));
    await act(async () =>
        fireEvent.click(screen.getByRole("button", { name: "Hide transactions" })),
    );
    expect(api.bulkTransactions).toHaveBeenCalled();
});

it("focuses a private link in a native window without materializing other transactions", async () => {
    resetStore();
    const id = "0195a72c-8e42-7b31-a5f0-92c8e71d460a";
    window.history.replaceState({}, "", `/transactions?selection=${id}`);
    vi.mocked(api.resolveTransactionLink).mockResolvedValueOnce({ ids: [1], size: 1 });
    const row = {
        ...tx(1, { amount: -1000, baseAmount: -1000, accountAmount: -1000 }),
        hidden: false,
        splits: [],
        refundIds: [],
        refundAmounts: {},
    };
    const ledger = new Ledger([row]);
    const state = seed({ transactions: [] });
    useStore.setState({
        snapshot: nativeSnapshot(state, ledger, 1),
        hiddenTx: [{ ...row, id: 2, hidden: true }],
        loadHiddenTx: vi.fn(),
    });
    const full = vi.spyOn(ledger, "window");
    const { container } = renderUI(<TransactionsPage />);
    await waitFor(() =>
        expect(container.querySelector('[data-transaction-id="1"]')).toHaveAttribute(
            "data-transfer-focus",
        ),
    );
    expect(screen.getByLabelText("Select transaction 2")).toBeInTheDocument();
    expect(full).not.toHaveBeenCalled();
});
