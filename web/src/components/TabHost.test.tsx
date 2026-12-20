import { describe, it, expect, beforeEach, vi } from "vitest";
import TabHost from "./TabHost.jsx";
import { fireEvent, renderUI, screen, waitFor, resetStore, seed, tx } from "../test/render.jsx";
import { useStore } from "../store.js";
import type { TabDescriptor } from "../types.js";

vi.mock("./AddTxTab.jsx", () => ({ default: () => <span>Add entry</span> }));
vi.mock("./ImportPanel.jsx", () => ({ default: () => <span>Import entries</span> }));
type StubProps = {
    collapse?: { onChange: (collapsed: boolean) => void };
    onClose: () => void;
    account?: { name?: string };
    user?: { email?: string };
    transaction?: { description?: string };
};

// each stub reports the props it was handed and exposes its close callback
vi.mock("./AccountDialogs.jsx", () => ({
    AccountReconcileTab: ({ balance }: { balance: number }) => <output>{balance}</output>,
    AccountEditTab: (props: StubProps) => (
        <div data-testid="account-edit" data-account={props.account?.name ?? ""}>
            <button onClick={props.onClose}>close account-edit</button>
        </div>
    ),
}));

vi.mock("./AdminSqlTab.jsx", () => ({
    default: (props: StubProps) => (
        <div data-testid="admin-sql">
            <button onClick={props.onClose}>close admin-sql</button>
        </div>
    ),
}));

vi.mock("./AdminTxTab.jsx", () => ({
    default: (props: StubProps) => (
        <div data-testid="admin-tx" data-user={props.user?.email ?? ""}>
            <button onClick={props.onClose}>close admin-tx</button>
        </div>
    ),
}));

vi.mock("./MigratePanel.jsx", () => ({
    default: (props: StubProps) => (
        <div data-testid="migrate">
            <button onClick={props.onClose}>close migrate</button>
        </div>
    ),
}));

vi.mock("./SplitTransactionTab.jsx", () => ({
    default: (props: StubProps) => (
        <div data-testid="tx-split" data-transaction={props.transaction?.description ?? ""}>
            <button onClick={() => props.collapse?.onChange(false)}>Expand split</button>
            <button onClick={props.onClose}>close tx-split</button>
        </div>
    ),
}));

const openTabs = (...tabs: TabDescriptor[]) => useStore.setState({ tabs });

describe("TabHost", () => {
    beforeEach(() => {
        resetStore();
        seed();
    });

    it("opens new records without IDs and mounts only the visible split strips", async () => {
        const ids = Array.from({ length: 80 }, (_, i) => i + 1);
        seed({ transactions: ids.map((id) => tx(id)) });
        for (const kind of ["account-edit", "tx-new", "statement-import", "tx-split"])
            useStore.getState().openTab(kind);
        useStore.getState().openSplitTabs(ids);
        useStore.getState().openSplitTabs([2, 1, ...ids.slice(2)]);
        renderUI(<TabHost />);
        expect(screen.getByText("Add entry")).toBeVisible();
        expect(await screen.findByText("Import entries")).toBeVisible();
        expect(screen.getByTestId("account-edit")).toBeVisible();
        expect(screen.getAllByTestId("tx-split").length).toBeLessThan(ids.length);
        vi.stubGlobal("innerWidth", 350);
        try {
            fireEvent(window, new Event("resize"));
            expect(screen.getAllByTestId("tx-split")).toHaveLength(13);
        } finally {
            vi.unstubAllGlobals();
        }
        fireEvent.click(screen.getAllByText("Expand split")[2]!);
        expect(
            useStore
                .getState()
                .tabs.some((t) => t.props["visited"] === true && t.props["collapsed"] === false),
        ).toBe(true);
    });
    it("can close a bank tab while its code is still loading", () => {
        openTabs({ id: 1, kind: "bank-sync", props: { accountId: 1 }, key: "bank-sync:1" });
        renderUI(<TabHost />);
        expect(screen.getByRole("status")).toHaveTextContent("Loading bank sync…");
        fireEvent.click(screen.getByRole("button", { name: "Close Bank sync" }));
        expect(useStore.getState().tabs).toHaveLength(0);
    });

    it("keeps the restored reconcile tab until the snapshot loads and closes it only if its account disappears", async () => {
        useStore.setState({ snapshot: null });
        openTabs({ id: 1, kind: "account-reconcile", props: { accountId: 1 }, key: null });
        renderUI(<TabHost />);
        expect(useStore.getState().tabs).toHaveLength(1);
        seed({
            accounts: [
                { id: 2, openingBalance: 300 },
                { id: 1, openingBalance: 12345 },
            ],
        });
        expect(await screen.findByText("12345")).toBeInTheDocument();
        seed({ accounts: [] });
        await waitFor(() => expect(useStore.getState().tabs).toHaveLength(0));
    });

    it("waits for the entire history before restoring a reconciliation balance", async () => {
        const snapshot = seed({ accounts: [{ id: 1, openingBalance: 800 }], transactions: [] });
        useStore.setState({ snapshot: { ...snapshot, transactionsTotal: 1 }, txProgress: null });
        openTabs({ id: 1, kind: "account-reconcile", props: { accountId: 1 }, key: null });
        renderUI(<TabHost />);
        expect(screen.queryByText("800")).not.toBeInTheDocument();
        expect(useStore.getState().tabs).toHaveLength(1);
        seed({
            accounts: [{ id: 1, openingBalance: 800 }],
            transactions: [tx(1, { accountId: 1, amount: -100, categoryId: 2 })],
        });
        expect(await screen.findByText("700")).toBeInTheDocument();
    });

    it("hands the account row of the open tab to the account editor", () => {
        openTabs({ id: 1, kind: "account-edit", props: { accountId: 1 }, key: null });
        renderUI(<TabHost />);
        expect(screen.getByTestId("account-edit")).toHaveAttribute("data-account", "Card");
    });

    it("closes the account tab when its account disappears from the snapshot", async () => {
        openTabs({ id: 1, kind: "account-edit", props: { accountId: 1 }, key: null });
        renderUI(<TabHost />);
        expect(screen.getByTestId("account-edit")).toBeInTheDocument();

        seed({ accounts: [] });
        await waitFor(() => expect(screen.queryByTestId("account-edit")).not.toBeInTheDocument());
        expect(useStore.getState().tabs).toHaveLength(0);
    });

    it("passes the subject user to the admin transactions tab", () => {
        const user = { id: 7, email: "person@example.test" };
        openTabs({ id: 1, kind: "admin-tx", props: { user }, key: null });
        renderUI(<TabHost />);
        expect(screen.getByTestId("admin-tx")).toHaveAttribute("data-user", "person@example.test");
    });

    it("hands the current transaction to the split tab", () => {
        seed({ transactions: [tx(1, { description: "Coffee" })] });
        openTabs({ id: 1, kind: "tx-split", props: { transactionId: 1 }, key: null });
        renderUI(<TabHost />);
        expect(screen.getByTestId("tx-split")).toHaveAttribute("data-transaction", "Coffee");
    });

    it("renders every open tab side by side and closes only the one asked for", async () => {
        openTabs(
            { id: 1, kind: "admin-tx", props: { user: { id: 7, email: "a@b.test" } }, key: null },
            { id: 2, kind: "admin-sql", props: {}, key: null },
            { id: 3, kind: "migrate", props: {}, key: null },
        );
        const { user } = renderUI(<TabHost />);
        expect(screen.getByTestId("admin-tx")).toBeInTheDocument();
        expect(screen.getByTestId("admin-sql")).toBeInTheDocument();
        expect(await screen.findByTestId("migrate")).toBeInTheDocument();

        await user.click(screen.getByRole("button", { name: "close admin-sql" }));
        await waitFor(() => expect(screen.queryByTestId("admin-sql")).not.toBeInTheDocument());
        expect(useStore.getState().tabs.map((t) => t.id)).toEqual([1, 3]);
        expect(screen.getByTestId("admin-tx")).toBeInTheDocument();
        expect(screen.getByTestId("migrate")).toBeInTheDocument();
    });

    it("drops a restored tab whose kind this build no longer knows", async () => {
        openTabs({ id: 1, kind: "unknown", props: {}, key: null });
        renderUI(<TabHost />);
        await waitFor(() => expect(useStore.getState().tabs).toHaveLength(0));
    });
});
