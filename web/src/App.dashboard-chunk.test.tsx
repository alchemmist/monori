import { act } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App.jsx";
import { useStore } from "./store.js";
import { renderUI, resetStore, screen, seed, setPath, waitFor } from "./test/render.jsx";

const loaded = vi.hoisted(() => vi.fn());
vi.mock("./pages/DashboardLayout.jsx", () => {
    loaded();
    return { default: () => <div data-testid="loaded-dashboard" /> };
});
vi.mock("./components/TabHost.jsx", () => ({ default: () => null }));
afterEach(() => setPath("/"));

it("warms on dashboard hover but not other links, before history allows mounting", async () => {
    resetStore();
    localStorage.clear();
    setPath("/budget");
    const snapshot = seed();
    useStore.setState({
        user: { id: 1, email: "ledger@example.com" },
        authChecked: true,
        checkAuth: vi.fn(async () => {}),
        load: vi.fn(async () => null),
    });
    const { user } = renderUI(
        <MemoryRouter initialEntries={["/budget"]}>
            <App theme="light" onThemeChange={() => {}} />
        </MemoryRouter>,
    );
    await act(async () => {
        await vi.dynamicImportSettled();
    });
    await user.hover(screen.getByRole("link", { name: "Transactions" }));
    await vi.dynamicImportSettled();
    expect(loaded).not.toHaveBeenCalled();
    await user.hover(screen.getByRole("link", { name: "Dashboard" }));
    await vi.dynamicImportSettled();
    expect(loaded).toHaveBeenCalledTimes(1);
    act(() =>
        useStore.setState({
            snapshot: { ...snapshot, transactionsTotal: 1 },
            txProgress: { loaded: 0, total: 1 },
        }),
    );
    await user.click(screen.getByRole("link", { name: "Dashboard" }));
    await waitFor(() => expect(loaded).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("loaded-dashboard")).not.toBeInTheDocument();
    act(() =>
        useStore.setState({ snapshot: { ...snapshot, transactionsTotal: 0 }, txProgress: null }),
    );
    expect(await screen.findByTestId("loaded-dashboard")).toBeInTheDocument();
});
