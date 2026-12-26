import { fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App.jsx";
import { useStore } from "./store.js";
import { renderUI, resetStore, screen, seed, setPath } from "./test/render.jsx";

const loaded = vi.hoisted(() => vi.fn());
vi.mock("./pages/DashboardLayout.jsx", () => {
    loaded();
    return { default: () => <div data-testid="loaded-dashboard" /> };
});
vi.mock("./components/TabHost.jsx", () => ({ default: () => null }));
afterEach(() => setPath("/"));

it("warms only the dashboard chunk on keyboard focus without navigating", async () => {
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
    renderUI(
        <MemoryRouter initialEntries={["/budget"]}>
            <App theme="light" onThemeChange={() => {}} />
        </MemoryRouter>,
    );
    fireEvent.focus(screen.getByRole("link", { name: "Transactions" }));
    await vi.dynamicImportSettled();
    expect(loaded).not.toHaveBeenCalled();
    fireEvent.focus(screen.getByRole("link", { name: "Dashboard" }));
    await vi.dynamicImportSettled();
    expect(loaded).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("loaded-dashboard")).not.toBeInTheDocument();
});
