import { act, type ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App.jsx";
import { useStore } from "./store.js";
import { budgetFixture } from "./test/budgetView.js";
import { renderUI, resetStore, screen, seed, setPath, tx, waitFor } from "./test/render.jsx";

const chunk = vi.hoisted(() => {
    let release!: (module: { default: () => ReactElement }) => void;
    const pending = new Promise<{ default: () => ReactElement }>((resolve) => {
        release = resolve;
    });
    return { pending, release };
});
vi.mock("./pages/TransactionsPage.jsx", () => chunk.pending);
vi.mock("./components/TabHost.jsx", () => ({ default: () => null }));

afterEach(() => setPath("/"));

it("waits for the transaction route chunk and commits its first rows before starting older pages", async () => {
    resetStore();
    localStorage.clear();
    setPath("/budget");
    const snapshot = seed({ transactions: [tx(2)] });
    const start = vi.fn(() => {
        expect(screen.getByTestId("loaded-transactions")).toBeInTheDocument();
    });
    const load = vi.fn(async (options?: { ledgerEntry?: boolean }) => {
        if (options?.ledgerEntry === true)
            useStore.setState({
                snapshot: { ...snapshot, transactionsTotal: 2 },
                txProgress: { loaded: 1, total: 2, start },
            });
        return null;
    });
    useStore.setState({
        snapshot: { ...budgetFixture(), transactionsTotal: 2 },
        user: { id: 1, email: "ledger@example.com" },
        authChecked: true,
        checkAuth: vi.fn(async () => {}),
        load,
    });
    const { user } = renderUI(
        <MemoryRouter initialEntries={["/budget"]}>
            <App theme="light" onThemeChange={() => {}} />
        </MemoryRouter>,
    );
    await user.click(screen.getByRole("link", { name: "Transactions" }));
    await waitFor(() => expect(load).toHaveBeenCalledWith({ ledgerEntry: true }));
    expect(screen.queryByTestId("loaded-transactions")).not.toBeInTheDocument();
    expect(start).not.toHaveBeenCalled();
    await act(async () => {
        chunk.release({ default: () => <div data-testid="loaded-transactions">First rows</div> });
    });
    expect(await screen.findByTestId("loaded-transactions")).toBeInTheDocument();
    expect(start).toHaveBeenCalledTimes(1);
});
