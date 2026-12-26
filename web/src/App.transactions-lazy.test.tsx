import { act } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App.jsx";
import { useStore } from "./store.js";
import { renderUI, resetStore, screen, seed, setPath } from "./test/render.jsx";

const loaded = vi.hoisted(() => vi.fn());
vi.mock("./pages/TransactionsPage.jsx", () => {
    loaded();
    return { default: () => <div data-testid="loaded-transactions" /> };
});
vi.mock("./components/TabHost.jsx", () => ({ default: () => null }));
afterEach(() => setPath("/"));

it("keeps the transaction chunk off the cold budget path and loads it only on entry", async () => {
    resetStore();
    localStorage.clear();
    setPath("/budget");
    seed();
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
    expect(loaded).not.toHaveBeenCalled();
    await user.click(screen.getByRole("link", { name: "Transactions" }));
    expect(await screen.findByTestId("loaded-transactions")).toBeInTheDocument();
    expect(loaded).toHaveBeenCalledTimes(1);
});
