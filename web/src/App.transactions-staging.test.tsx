import { act } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App.jsx";
import { useStore } from "./store.js";
import { renderUI, resetStore, screen, seed, setPath, waitFor } from "./test/render.jsx";

const route = vi.hoisted(() => ({
    Page: vi.fn(() => null),
    lazyLoad: vi.fn(),
    downloaded: vi.fn(),
}));
vi.mock("./pages/TransactionsPage.jsx", () => {
    route.downloaded();
    return { default: route.Page };
});
vi.mock("./components/TabHost.jsx", () => ({ default: () => null }));
vi.mock("react", async (importOriginal) => {
    const react = await importOriginal<typeof import("react")>();
    return {
        ...react,
        lazy: (load: Parameters<typeof react.lazy>[0]) => {
            let module: Awaited<ReturnType<typeof load>> | undefined;
            const Lazy = react.lazy(async () => {
                module = await load();
                return module;
            });
            return (props: Record<string, unknown>) => {
                if (module?.default === route.Page) route.lazyLoad();
                return react.createElement(Lazy, props);
            };
        },
    };
});
afterEach(() => setPath("/"));

it.each(["cold", "warm"])(
    "keeps Suspense staging only for a cold Transactions entry (%s)",
    async (entry) => {
        resetStore();
        localStorage.clear();
        route.Page.mockClear();
        route.lazyLoad.mockClear();
        const path = entry === "cold" ? "/transactions" : "/budget";
        setPath(path);
        seed();
        useStore.setState({
            user: { id: 1, email: "ledger@example.com" },
            authChecked: true,
            loading: entry === "cold",
            checkAuth: vi.fn(async () => {}),
            load: vi.fn(async () => null),
        });
        const { user } = renderUI(
            <MemoryRouter initialEntries={[path]}>
                <App theme="light" onThemeChange={() => {}} />
            </MemoryRouter>,
        );
        if (entry === "cold") {
            await act(async () => {
                await vi.dynamicImportSettled();
            });
            expect(route.downloaded).toHaveBeenCalled();
            act(() => useStore.setState({ loading: false }));
        } else await user.click(screen.getByRole("link", { name: "Transactions" }));
        await waitFor(() => expect(route.Page).toHaveBeenCalled());
        expect(route.lazyLoad.mock.calls.length > 0).toBe(entry === "cold");
    },
);
