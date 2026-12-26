import { addFilter } from "./test/transactionFilter.js";
import { budgetFixture, budgetBootstrapFixture } from "./test/budgetView.js";
import { revisions } from "./engine/ledger.js";
import * as kernel from "./engine/kernel.js";
import * as budget from "./engine/budget.js";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import App from "./App.jsx";
import { api, readToken } from "./api.js";
import {
    renderUI,
    screen,
    waitFor,
    atDemo,
    setPath,
    resetStore,
    seed,
    tx,
} from "./test/render.jsx";
import { useStore, refreshLive } from "./store.js";

vi.mock("./api.js");
vi.mock("./components/TabHost.jsx", () => ({
    default: () => <div data-testid="tab-host" />,
}));

// the admin page has a data load of its own; App's guard is what is under test
vi.mock("./pages/AdminPage.jsx", () => ({
    default: () => <div data-testid="admin-page">Admin page</div>,
}));

// this Node build ships no localStorage and App reads it on mount
const existingStorage: unknown = Reflect.get(globalThis, "localStorage");
if (existingStorage == null) {
    const data = new Map<string, string>();
    globalThis.localStorage = {
        get length() {
            return data.size;
        },
        key: (index) => [...data.keys()][index] ?? null,
        getItem: (key) => data.get(key) ?? null,
        setItem: (key, value) => void data.set(key, String(value)),
        removeItem: (key) => void data.delete(key),
        clear: () => data.clear(),
    };
}

const CURRENT_YEAR = new Date().getFullYear();

/** The app under the demo dataset, already filled — the shell tests want data. */
function renderDemo() {
    atDemo();
    return renderUI(
        <MemoryRouter>
            <App theme="light" onThemeChange={() => {}} />
        </MemoryRouter>,
    );
}

function LocationPage() {
    const location = useLocation();
    return <div data-testid="current-location">{location.pathname}</div>;
}

function renderRoute(path: string) {
    setPath(path);
    return renderUI(
        <MemoryRouter initialEntries={[path]}>
            <Routes>
                <Route path="/welcome" element={<LocationPage />} />
                <Route path="/login" element={<LocationPage />} />
                <Route path="/demo/budget" element={<LocationPage />} />
                <Route path="*" element={<App theme="light" onThemeChange={() => {}} />} />
            </Routes>
        </MemoryRouter>,
    );
}

beforeEach(() => {
    resetStore();
    localStorage.clear();
    vi.resetAllMocks();
    vi.mocked(api.recurring).mockResolvedValue({
        rows: [],
        createdTransactionIds: [],
        dueReminderIds: [],
        materializationTruncated: false,
    });
});

afterEach(() => {
    setPath("/");
});

it.each([
    ["/budget", null, 0],
    ["/budget", "", 0],
    ["/budget", "session", 1],
    ["/demo/budget", null, 0],
    ["/demo/budget", "", 0],
    ["/demo/budget", "session", 0],
] as const)("warms WASM only for a signed-in entry (%s, %s)", (path, token, calls) => {
    setPath(path);
    vi.mocked(readToken).mockReturnValue(token);
    useStore.setState({ load: vi.fn(async () => null), checkAuth: vi.fn(async () => {}) });
    const ready = vi.spyOn(kernel, "ensureKernelReady").mockResolvedValue();
    renderUI(
        <MemoryRouter initialEntries={[path]}>
            <App theme="light" onThemeChange={() => {}} />
        </MemoryRouter>,
    );
    expect(ready).toHaveBeenCalledTimes(calls);
    ready.mockRestore();
});

describe("App", () => {
    it("keeps only the latest pending message until authentication or logout", async () => {
        useStore.getState().notify({ title: "Earlier" });
        useStore.getState().notify({ title: "Pending" });
        renderRoute("/budget");
        await screen.findByTestId("current-location");
        expect(useStore.getState().toast?.title).toBe("Pending");
        act(() => useStore.getState().logout());
        expect(useStore.getState().toast).toBeNull();
    });
    it("consumes each store notification once so it cannot replay in a later workspace", async () => {
        renderDemo();
        await screen.findByText("Demo");
        act(() => useStore.getState().notify({ title: "Budget saved" }));
        expect(await screen.findByText("Budget saved")).toBeInTheDocument();
        expect(useStore.getState().toast).toBeNull();
    });

    it("renders the sidebar, the logo and the demo banner once the data is in", async () => {
        const { container, user } = renderDemo();
        await waitFor(() =>
            expect(container.querySelector<HTMLElement>(".sidebar")!).toBeInTheDocument(),
        );
        expect(screen.getByRole("main")).toHaveAttribute("tabindex", "-1");
        expect(screen.getByTitle("monori")).toBeInTheDocument();
        expect(screen.getByText("Demo")).toBeInTheDocument();
        expect(screen.getByText(/Sample data/)).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "hide" }));
        expect(screen.queryByText("Demo")).not.toBeInTheDocument();
    });

    it("shows every navigation destination and marks Budget as the landing page", async () => {
        renderDemo();
        const budget = await screen.findByRole("link", { name: "Budget" });
        expect(budget).toHaveClass("sidebar__item_active");
        for (const title of ["Dashboard", "Transactions", "Accounts", "Categories"]) {
            expect(screen.getByRole("link", { name: title })).not.toHaveClass(
                "sidebar__item_active",
            );
        }
    });

    it("opens Recurring from the demo sidebar without contacting the server", async () => {
        const load = vi.fn(async () => null);
        useStore.setState({ load });
        const { user } = renderDemo();
        expect(load).toHaveBeenCalledTimes(1);
        await user.click(await screen.findByRole("link", { name: "Recurring" }));
        expect(await screen.findByText("Schedules are unavailable in demo mode.")).toBeVisible();
        expect(screen.getByRole("button", { name: "Add schedule" })).toBeDisabled();
        expect(api.recurring).not.toHaveBeenCalled();
    });

    it("waits for due schedules before reading the ledger and announces startup reminders", async () => {
        let finish!: (value: Awaited<ReturnType<typeof api.recurring>>) => void;
        vi.mocked(api.recurring).mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    finish = resolve;
                }),
        );
        localStorage.setItem("monori_token", "session");
        vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
        vi.mocked(api.snapshot).mockResolvedValue(seed());
        renderRoute("/accounts");
        await waitFor(() => expect(api.recurring).toHaveBeenCalledTimes(1));
        expect(api.snapshot).not.toHaveBeenCalled();
        finish({
            rows: [],
            createdTransactionIds: [3],
            dueReminderIds: [4],
            materializationTruncated: false,
        });
        expect(await screen.findByText("1 recurring transaction is due")).toBeVisible();
        expect(api.snapshot).toHaveBeenCalledTimes(1);
    });

    it("discards startup reminders and the pending ledger read on logout", async () => {
        const load = vi.fn(async () => null);
        useStore.setState({
            user: { id: 1, email: "test@example.com" },
            authChecked: true,
            checkAuth: vi.fn(async () => {}),
            load,
        });
        vi.mocked(api.recurring).mockImplementationOnce(async () => {
            useStore.getState().logout();
            return {
                rows: [],
                createdTransactionIds: [],
                dueReminderIds: [4, 5, 6],
                materializationTruncated: false,
            };
        });
        renderRoute("/accounts");
        await screen.findByTestId("current-location");
        expect(api.recurring).toHaveBeenCalledTimes(1);
        expect(load).not.toHaveBeenCalled();
        expect(screen.queryByText("3 recurring transactions are due")).not.toBeInTheDocument();
    });

    it("does not try to hydrate a partial budget again after a ledger error", async () => {
        const load = vi.fn(async () => null);
        useStore.setState({
            user: { id: 1, email: "test@example.com" },
            authChecked: true,
            checkAuth: vi.fn(async () => {}),
            load,
            snapshot: budgetFixture(),
            error: "Failed to fetch",
        });
        await act(async () => {
            renderRoute("/accounts");
        });
        expect(load).toHaveBeenCalledTimes(1);
    });

    it("keeps loading the ledger if the schedule check fails", async () => {
        localStorage.setItem("monori_token", "session");
        vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
        vi.mocked(api.recurring).mockRejectedValueOnce(new Error("offline"));
        vi.mocked(api.snapshot).mockResolvedValue(seed());
        renderRoute("/accounts");
        await waitFor(() => expect(api.snapshot).toHaveBeenCalledTimes(1));
        expect(api.recurring).toHaveBeenCalledTimes(1);
        expect(screen.queryByText("0 recurring transactions are due")).not.toBeInTheDocument();
    });

    it("switches the content pane when a sidebar destination is clicked", async () => {
        const { user } = renderDemo();
        const budget = await screen.findByRole("link", { name: "Budget" });
        expect(screen.getByRole("heading", { name: "Budget" })).toBeInTheDocument();

        expect(screen.queryByRole("heading", { name: "Transactions" })).not.toBeInTheDocument();
        const transactions = screen.getByRole("link", { name: "Transactions" });
        await user.click(transactions);
        await act(() => vi.dynamicImportSettled());
        expect(await screen.findByRole("heading", { name: "Transactions" })).toBeInTheDocument();
        expect(transactions).toHaveClass("sidebar__item_active");
        expect(budget).not.toHaveClass("sidebar__item_active");
        expect(screen.queryByRole("heading", { name: "Budget" })).not.toBeInTheDocument();
        expect(screen.queryByRole("status", { name: "Loading" })).not.toBeInTheDocument();
        await addFilter(user, "Amount");
        await user.type(screen.getByLabelText("Minimum amount"), "123.45");
        expect(screen.getByTitle("Filter by amount")).toHaveAttribute("data-variant", "light");
    });

    it("opens Categories without mounting unrelated pages", async () => {
        const { user } = renderDemo();
        await user.click(await screen.findByRole("link", { name: "Categories" }));
        await act(() => vi.dynamicImportSettled());
        expect(await screen.findByRole("heading", { name: "Categories" })).toBeVisible();
        expect(screen.queryByRole("heading", { name: "Settings" })).not.toBeInTheDocument();
        expect(screen.queryByRole("heading", { name: "Transactions" })).not.toBeInTheDocument();
    });

    it("marks Settings as active and opens the spreadsheet migration tab", async () => {
        const { user } = renderDemo();
        const settings = await screen.findByRole("link", { name: "Settings" });

        await user.click(settings);
        await act(() => vi.dynamicImportSettled());

        expect(await screen.findByRole("heading", { name: "Settings" })).toBeVisible();
        expect(screen.queryByRole("heading", { name: "Categories" })).not.toBeInTheDocument();
        expect(settings).toHaveClass("sidebar__item_active");
        await user.click(await screen.findByRole("button", { name: "Migrate from spreadsheet" }));
        expect(useStore.getState().tabs).toMatchObject([{ kind: "migrate" }]);
    });

    it("redirects the demo root to its Budget route", async () => {
        renderRoute("/demo");

        expect(await screen.findByTestId("current-location")).toHaveTextContent("/demo/budget");
    });

    it("renders Not Found for an unknown demo route", async () => {
        renderRoute("/demo/unknown");

        expect(await screen.findByRole("heading", { name: "404" })).toBeInTheDocument();
    });

    it("redirects a signed-out app route to login", async () => {
        renderRoute("/budget");

        expect(await screen.findByTestId("current-location")).toHaveTextContent("/login");
    });

    it("redirects the signed-out app root to welcome", async () => {
        renderRoute("/");

        expect(await screen.findByTestId("current-location")).toHaveTextContent("/welcome");
    });

    it("renders Not Found for a signed-in non-admin opening /admin", async () => {
        useStore.setState({
            authChecked: true,
            loading: false,
            user: { id: 1, email: "user@example.com", isAdmin: false },
        });

        useStore.getState().notify({ title: "Authenticated" });
        renderRoute("/admin");
        expect(useStore.getState().toast).toBeNull();

        expect(await screen.findByRole("heading", { name: "404" })).toBeInTheDocument();
        expect(screen.queryByTestId("admin-page")).not.toBeInTheDocument();
    });

    it("renders Not Found for the demo admin route", async () => {
        renderRoute("/demo/admin");

        expect(await screen.findByRole("heading", { name: "404" })).toBeInTheDocument();
    });

    it("offers years up to the one after the latest data or the current year", async () => {
        const { user } = renderDemo();
        await screen.findByRole("heading", { name: "Budget" });
        await user.click(screen.getByRole("button", { name: String(CURRENT_YEAR) }));
        const years = (await screen.findAllByRole("option")).map((o) => o.textContent);
        expect(years[0]).toBe("2020");
        expect(years.at(-1)).toBe(String(CURRENT_YEAR + 1));
    });

    it("shows the roadmap destinations as disabled", async () => {
        renderDemo();
        await screen.findByRole("link", { name: "Budget" });
        const soon = screen.getByText("Net worth").closest<HTMLElement>(".sidebar__item")!;
        expect(soon).toHaveAttribute("aria-disabled", "true");
        expect(soon.tagName).toBe("DIV");
    });

    it("links out to the docs and to a pre-filled bug report", async () => {
        renderDemo();
        await screen.findByRole("link", { name: "Budget" });
        expect(screen.getByRole("link", { name: "Docs" })).toHaveAttribute("href", "/docs");
        expect(screen.getByRole("link", { name: "Report a bug" })).toHaveAttribute(
            "href",
            expect.stringContaining("github.com/alchemmist/monori/issues/new?labels=bug"),
        );
    });

    it("animates the rail and content together and cancels both on reversal", async () => {
        const { container, user } = renderDemo();
        await screen.findByRole("link", { name: "Budget" });
        const nav = container.querySelector<HTMLElement>(".sidebar")!;
        const main = container.querySelector("main")!;
        const rail = { cancel: vi.fn(), onfinish: null as (() => void) | null };
        const page = { cancel: vi.fn() };
        const animateRail = vi.fn(() => rail);
        const animatePage = vi.fn(() => page);
        Object.defineProperty(nav, "animate", { value: animateRail });
        Object.defineProperty(main, "animate", { value: animatePage });
        const bounds = vi
            .spyOn(nav, "getBoundingClientRect")
            .mockImplementation(
                () =>
                    new DOMRect(0, 0, nav.classList.contains("sidebar_collapsed") ? 60 : 208, 900),
            );
        vi.spyOn(main, "getBoundingClientRect").mockReturnValue(new DOMRect(208, 0, 1000, 900));
        await user.click(screen.getByLabelText("Collapse sidebar"));
        expect(nav).toHaveAttribute("data-rail", "false");
        expect(animateRail).toHaveBeenCalledWith(
            [{ width: "208px" }, { width: "60px" }],
            expect.anything(),
        );
        expect(animatePage).toHaveBeenCalledWith(
            [{ transform: "translateX(0px)" }, { transform: "translateX(-148px)" }],
            expect.anything(),
        );
        bounds.mockReturnValueOnce(new DOMRect(0, 0, 120, 900));
        await user.click(screen.getByLabelText("Expand sidebar"));
        expect(rail.cancel).toHaveBeenCalledOnce();
        expect(page.cancel).toHaveBeenCalledOnce();
        expect(animatePage).toHaveBeenLastCalledWith(
            [{ transform: "translateX(-88px)" }, { transform: "translateX(0px)" }],
            expect.anything(),
        );
        act(() => {
            rail.onfinish!();
        });
        expect(nav).toHaveAttribute("data-rail", "false");
        await user.click(screen.getByLabelText("Collapse sidebar"));
        act(() => {
            rail.onfinish!();
        });
        expect(nav).toHaveAttribute("data-rail", "true");
    });

    it("changes width without animating when motion is reduced", async () => {
        const { container, user } = renderDemo();
        await screen.findByRole("link", { name: "Budget" });
        const nav = container.querySelector<HTMLElement>(".sidebar")!;
        const media = window.matchMedia.bind(window);
        vi.spyOn(window, "matchMedia").mockImplementation((query) =>
            Object.assign(media(query), { matches: query === "(prefers-reduced-motion: reduce)" }),
        );
        vi.spyOn(nav, "getBoundingClientRect")
            .mockReturnValueOnce(new DOMRect(0, 0, 208, 900))
            .mockReturnValue(new DOMRect(0, 0, 60, 900));
        const animate = vi.spyOn(nav, "animate");
        await user.click(screen.getByLabelText("Collapse sidebar"));
        expect(nav).toHaveClass("sidebar_collapsed");
        expect(animate).not.toHaveBeenCalled();
    });

    it("restores the saved rail without animating it on initial load", async () => {
        localStorage.setItem("sidebar_collapsed", "1");
        const { container } = renderDemo();
        await screen.findByRole("link", { name: "Budget" });
        expect(container.querySelector(".sidebar")).toHaveClass("sidebar_collapsed");
        expect(screen.getByRole("button", { name: "Expand sidebar" })).toBeInTheDocument();
    });

    it("collapses the sidebar and remembers the choice", async () => {
        const { container, user } = renderDemo();
        await screen.findByRole("link", { name: "Budget" });
        const sidebar = container.querySelector<HTMLElement>(".sidebar")!;
        expect(sidebar).not.toHaveClass("sidebar_collapsed");

        await user.click(screen.getByLabelText("Collapse sidebar"));
        await waitFor(() => expect(sidebar).toHaveClass("sidebar_collapsed"));
        expect(localStorage.getItem("sidebar_collapsed")).toBe("1");

        await user.click(screen.getByLabelText("Expand sidebar"));
        await waitFor(() => expect(sidebar).not.toHaveClass("sidebar_collapsed"));
        expect(localStorage.getItem("sidebar_collapsed")).toBe("0");
    });

    it("replaces the app with a loader while the snapshot is on its way", async () => {
        renderDemo();
        await screen.findByRole("link", { name: "Budget" });
        act(() => useStore.setState({ loading: true }));
        expect(await screen.findByRole("status", { name: "Loading" })).toBeInTheDocument();
        expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
        expect(screen.queryByRole("link", { name: "Budget" })).not.toBeInTheDocument();
    });

    it("replaces the app with the failure message when loading fails", async () => {
        renderDemo();
        await screen.findByRole("link", { name: "Budget" });
        useStore.setState({ error: "Failed to fetch" });
        expect(await screen.findByText("Failed to load data: Failed to fetch")).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Budget" })).not.toBeInTheDocument();
    });

    describe("admin", () => {
        /** A signed-in session outside /demo, so the admin guards actually run. */
        async function renderSignedIn(isAdmin: boolean) {
            setPath("/");
            localStorage.setItem("monori_token", "t");
            vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "a@example.test", isAdmin });
            vi.mocked(api.snapshot).mockResolvedValue({
                accounts: [],
                groups: [],
                categories: [],
                budgets: [],
                transactions: [],
                transactionsTotal: 0,
                transfers: [],
                connections: [],
            });
            const rendered = renderUI(
                <MemoryRouter>
                    <App theme="light" onThemeChange={() => {}} />
                </MemoryRouter>,
            );
            await screen.findByRole("link", { name: "Budget" });
            expect(screen.queryByText("Demo")).toBeNull();
            return rendered;
        }

        it("opens the admin page for an admin", async () => {
            const { user } = await renderSignedIn(true);
            const admin = screen.getByRole("link", { name: "Admin" });
            expect(admin).not.toHaveClass("sidebar__item_active");
            expect(admin).not.toHaveAttribute("title");
            await user.click(screen.getByLabelText("Collapse sidebar"));
            expect(admin).toHaveAttribute("title", "Admin");

            await user.click(admin);

            expect(await screen.findByTestId("admin-page")).toBeInTheDocument();
            expect(admin).toHaveClass("sidebar__item_active");
        });

        it("does not render the admin page once the session loses its admin rights", async () => {
            const { user } = await renderSignedIn(true);
            await user.click(screen.getByRole("link", { name: "Admin" }));
            await screen.findByTestId("admin-page");

            // the render guard next to the link guard: dropping the flag must
            // take the page down, not just the sidebar entry
            useStore.setState({ user: { id: 1, email: "a@example.test", isAdmin: false } });
            await waitFor(() =>
                expect(screen.queryByRole("button", { name: "Admin" })).not.toBeInTheDocument(),
            );
            expect(screen.queryByTestId("admin-page")).not.toBeInTheDocument();
        });

        it("hides the admin link from a non-admin session", async () => {
            await renderSignedIn(false);
            expect(screen.queryByRole("link", { name: "Admin" })).not.toBeInTheDocument();
            expect(screen.getByRole("link", { name: "Settings" })).toBeInTheDocument();
        });
    });
});

it.each([false, true])(
    "keeps committed transfer recovery mounted after a background refresh fails (incomplete=%s)",
    async (incomplete) => {
        resetStore();
        localStorage.setItem("monori_token", "session");
        const currentUser = { id: 1, email: "test@example.com" };
        vi.mocked(api.authMe).mockResolvedValue(currentUser);
        useStore.setState({ user: currentUser, authChecked: true });
        const before = seed({
            accounts: [
                { id: 1, name: "Bank A" },
                { id: 2, name: "Bank B" },
            ],
            transactions: [
                tx(1, {
                    amount: 100,
                    accountId: 1,
                    date: new Date().toISOString(),
                    description: "Incoming",
                }),
            ],
        });
        if (incomplete) before.transactionsTotal = 10;
        vi.mocked(api.transactions).mockReturnValue(new Promise(() => {}));
        vi.mocked(api.snapshot)
            .mockResolvedValueOnce(before)
            .mockRejectedValueOnce(new Error("offline"))
            .mockRejectedValueOnce(new Error("still offline"))
            .mockResolvedValue(before);
        const convert = vi
            .spyOn(api, "convertToTransfer")
            .mockResolvedValue({ transferId: "committed" });
        const { user } = renderRoute("/transactions");
        await user.click(await screen.findByLabelText(/^Select transaction /));
        await user.click(await screen.findByRole("button", { name: "Convert to transfer" }));
        await user.click(screen.getByRole("button", { name: /From account/ }));
        await user.click(await screen.findByRole("option", { name: "Bank B", hidden: true }));
        await user.click(screen.getByRole("button", { name: "Create transfer" }));
        expect(await screen.findByRole("dialog", { name: "Transfer created" })).toBeInTheDocument();
        expect(screen.getByRole("dialog", { name: "Transfer created" })).toHaveTextContent(
            "offline",
        );
        expect(screen.queryByText(/Failed to load data/)).not.toBeInTheDocument();
        if (incomplete) {
            expect(useStore.getState().txProgress).toEqual({ loaded: 1, total: 10 });
            await user.click(screen.getByRole("button", { name: "Close" }));
            await user.click(screen.getByRole("link", { name: "Budget" }));
            expect(await screen.findByRole("status", { name: "Loading" })).toHaveTextContent(/^$/);
            expect(screen.queryByText(/Loading transactions|Calculating your budget/)).toBeNull();
            expect(convert).toHaveBeenCalledOnce();
            return;
        }
        await user.click(screen.getByRole("button", { name: "Retry refresh" }));
        await waitFor(() =>
            expect(screen.getByRole("dialog", { name: "Transfer created" })).toHaveTextContent(
                "still offline",
            ),
        );
        await user.click(screen.getByRole("button", { name: "Retry refresh" }));
        await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
        expect(convert).toHaveBeenCalledOnce();
    },
);

it("keeps ordinary account refresh failures visible", async () => {
    resetStore();
    localStorage.setItem("monori_token", "session");
    const currentUser = { id: 1, email: "test@example.com" };
    vi.mocked(api.authMe).mockResolvedValue(currentUser);
    useStore.setState({ user: currentUser, authChecked: true });
    const before = seed({ accounts: [{ id: 1 }] });
    vi.mocked(api.snapshot)
        .mockResolvedValueOnce(before)
        .mockRejectedValue(new Error("balance refresh failed"));
    vi.spyOn(api, "reconcileAccount").mockResolvedValue({ delta: 100 });
    renderRoute("/accounts");
    await screen.findByRole("heading", { name: "Accounts" });
    await useStore.getState().reconcileAccount(1, 100);
    expect(
        await screen.findByText(/Failed to load data: Error: balance refresh failed/),
    ).toBeInTheDocument();
});

it("does not render a retained previous-user ledger when a new user's load fails", async () => {
    resetStore();
    seed({ transactions: [tx(1, { description: "Private previous ledger" })] });
    useStore.setState({ user: { id: 1, email: "previous@example.com" }, authChecked: true });
    useStore.getState().logout();
    const currentUser = { id: 2, email: "next@example.com" };
    vi.mocked(api.authLogin).mockResolvedValue({ access_token: "next-session" });
    vi.mocked(api.authMe).mockResolvedValue(currentUser);
    await useStore.getState().login(currentUser.email, "password");
    vi.mocked(api.snapshot).mockRejectedValue(new Error("new-user load failed"));
    renderRoute("/transactions");
    expect(
        await screen.findByText(/Failed to load data: Error: new-user load failed/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Private previous ledger")).not.toBeInTheDocument();
});

it.each([
    "mixed",
    "incomplete",
    "loading",
    "dashboard",
    "accounts",
    "transactions",
    "budgetLoading",
])("withholds projections for %s history", async (mode) => {
    localStorage.setItem("monori_token", "session");
    const user = { id: 1, email: "test@example.com" };
    vi.mocked(api.authMe).mockResolvedValue(user);
    useStore.setState({ user, authChecked: true });
    const snapshot = seed({
        accounts: [
            { id: 1, currency: "RUB" },
            { id: 2, currency: "USD" },
        ],
    });
    vi.mocked(api.snapshot).mockResolvedValue({
        ...snapshot,
        transactionsTotal: mode === "mixed" ? 0 : 10,
    });
    // Exercise cold entry, not a refresh of the complete list installed by seed().
    if (mode === "loading") useStore.setState({ snapshot: null, loading: true });
    if (mode === "loading" || mode === "budgetLoading")
        vi.mocked(api.transactions).mockReturnValue(new Promise(() => {}));
    else vi.mocked(api.transactions).mockRejectedValue(new Error("offline"));
    renderRoute(
        mode === "transactions"
            ? "/transactions"
            : mode === "dashboard"
              ? "/dashboard"
              : mode === "loading" || mode === "accounts"
                ? "/accounts"
                : "/budget",
    );
    if (mode === "loading")
        await waitFor(() => expect(useStore.getState().txProgress).not.toBeNull());
    if (mode === "budgetLoading") {
        await waitFor(() => expect(useStore.getState().txProgress).not.toBeNull());
        act(() => useStore.setState({ snapshot: { ...snapshot, transactionsTotal: 0 } }));
    }
    if (mode === "transactions") {
        await waitFor(() => expect(useStore.getState().snapshot?.transactionsTotal).toBe(10));
        expect(screen.queryByText(/history is incomplete/)).not.toBeInTheDocument();
        return;
    }
    if (mode === "loading" || mode === "budgetLoading")
        expect(await screen.findByRole("status", { name: "Loading" })).toBeInTheDocument();
    else
        expect(
            await screen.findByText(
                mode === "mixed" ? /require accounts in one currency/ : /history is incomplete/,
            ),
        ).toBeInTheDocument();
    if (mode === "loading" || mode === "accounts")
        expect(screen.queryByText(/New account/i)).not.toBeInTheDocument();
    if (mode !== "mixed")
        expect(
            screen.queryByText(/require accounts in one currency|Cannot calculate this ledger/),
        ).not.toBeInTheDocument();
    if (mode === "loading")
        expect(screen.queryByText(/history is incomplete/)).not.toBeInTheDocument();
});

it.each(["accounts", "transactions", "categories", "budget", "dashboard"])(
    "does not calculate the mixed currency ledger outside reporting pages: %s",
    async (page) => {
        localStorage.setItem("monori_token", "session");
        const user = { id: 1, email: "test@example.com" };
        vi.mocked(api.authMe).mockResolvedValue(user);
        useStore.setState({ user, authChecked: true });
        const snapshot = seed({
            accounts: [
                { id: 1, currency: "RUB" },
                { id: 2, currency: "USD" },
            ],
        });
        vi.mocked(api.snapshot).mockResolvedValue({ ...snapshot, transactionsTotal: 0 });
        const { container } = renderRoute(`/${page}`);
        await waitFor(() => expect(container.querySelector(".sidebar")).toBeInTheDocument());
        if (page !== "accounts") expect(screen.queryByText("New account")).not.toBeInTheDocument();
        if (page === "budget" || page === "dashboard")
            expect(await screen.findByText(/require accounts in one currency/)).toBeVisible();
        else expect(screen.queryByText(/require accounts in one currency/)).not.toBeInTheDocument();
        expect(screen.queryByText(/history is incomplete/)).not.toBeInTheDocument();
    },
);

it("shows the native table while WASM is stalled and reuses it when editing becomes ready", async () => {
    localStorage.setItem("monori_token", "session");
    vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
    const view = budgetBootstrapFixture();
    vi.mocked(api.snapshot)
        .mockResolvedValueOnce(view)
        .mockResolvedValue({ ...view.budgetView!.original, transactions: [tx(1)] });
    let resume!: () => void;
    const ready = vi.spyOn(kernel, "ensureKernelReady").mockReturnValue(
        new Promise<void>((resolve) => {
            resume = resolve;
        }),
    );
    const compute = vi.spyOn(budget, "computeRange");
    const { user, container } = renderRoute("/budget");
    await screen.findByText("Preparing editing and goals…");
    expect(screen.getByRole("region", { name: "Year budget grid" })).toBeVisible();
    expect(screen.getByText("Groceries")).toBeVisible();
    expect(container.querySelector(".budget-cell[role=button]")).toBeNull();
    expect(screen.getByRole("button", { name: "Add category" })).toBeDisabled();
    expect(container.querySelector(".yg-row-menu button")).toBeNull();
    expect(screen.queryByTestId("tab-host")).toBeNull();
    expect(compute).not.toHaveBeenCalled();
    await user.click(screen.getByRole("link", { name: "Settings" }));
    expect(screen.queryByRole("region", { name: "Year budget grid" })).toBeNull();
    expect(screen.queryByTestId("tab-host")).toBeNull();
    await user.click(screen.getByRole("link", { name: "Budget" }));
    await screen.findByText("Preparing editing and goals…");
    await act(async () => resume());
    await screen.findByRole("heading", { name: "Budget" });
    expect(container.querySelector(".budget-cell[role=button]")).not.toBeNull();
    expect(container.querySelector(".yg-row-menu button")).not.toBeNull();
    expect(screen.getByTestId("tab-host")).toBeInTheDocument();
    expect(compute).not.toHaveBeenCalled();
    act(() =>
        useStore.setState({
            snapshot: {
                ...view,
                budgets: [
                    ...view.budgets,
                    { categoryId: 2, year: CURRENT_YEAR, month: 2, amount: 60000 },
                ],
            },
        }),
    );
    await waitFor(() => expect(compute).toHaveBeenCalled());
    expect(
        [...container.querySelectorAll(".budget-cell")].some((cell) => cell.textContent === "600"),
    ).toBe(true);
    await user.click(screen.getByRole("link", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Settings" });
    ready.mockRestore();
    compute.mockRestore();
});

it("keeps a live ledger fallback gated until the pending kernel is ready", async () => {
    localStorage.setItem("monori_token", "session");
    vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
    const view = budgetBootstrapFixture();
    const fallback = { ...view.budgetView!.original, transactionsTotal: 0 };
    vi.mocked(api.snapshot).mockResolvedValueOnce(view).mockResolvedValue(fallback);
    let resume!: () => void;
    const ready = vi.spyOn(kernel, "ensureKernelReady").mockReturnValue(
        new Promise<void>((resolve) => {
            resume = resolve;
        }),
    );
    renderRoute("/budget");
    await screen.findByText("Preparing editing and goals…");
    await act(async () => {
        expect(await refreshLive(() => true)).toBe(true);
    });
    expect(screen.queryByRole("region", { name: "Year budget grid" })).toBeNull();
    expect(screen.queryByTestId("tab-host")).toBeNull();
    await act(async () => resume());
    await screen.findByRole("heading", { name: "Budget" });
    expect(useStore.getState().snapshot).toBe(fallback);
    ready.mockRestore();
});

it("warms the ledger privately while showing the budget", async () => {
    localStorage.setItem("monori_token", "session");
    vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
    const view = budgetFixture();
    vi.mocked(api.snapshot)
        .mockResolvedValueOnce(view)
        .mockResolvedValue({ ...view.budgetView!.original, transactions: [tx(1)] });
    const { user } = renderRoute("/budget");
    await screen.findByRole("heading", { name: "Budget" });
    expect(api.snapshot).toHaveBeenCalledWith({ budgetFloor: 2020, light: true });
    expect(api.transactions).not.toHaveBeenCalled();
    expect(screen.queryByRole("progressbar")).toBeNull();
    for (const name of ["Categories", "Settings", "Budget"]) {
        await user.click(screen.getByRole("link", { name }));
        await screen.findByRole("heading", { name });
        expect(useStore.getState().snapshot).toBe(view);
    }
    expect(api.transactions).not.toHaveBeenCalled();
    await user.click(screen.getByRole("link", { name: "Accounts" }));
    await screen.findByRole("heading", { name: "Accounts" });
    expect(api.snapshot).toHaveBeenCalledTimes(2);
    expect(useStore.getState().snapshot?.budgetView).toBeUndefined();
});

it("replaces the budget basis when its categories change", async () => {
    localStorage.setItem("monori_token", "session");
    vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
    const view = budgetFixture();
    const updated = budgetFixture();
    vi.mocked(api.snapshot)
        .mockResolvedValueOnce(view)
        .mockResolvedValueOnce({ ...view.budgetView!.original, transactions: [tx(1)] })
        .mockResolvedValue(updated);
    renderRoute("/budget");
    await screen.findByRole("heading", { name: "Budget" });
    act(() => useStore.setState({ snapshot: { ...view, categories: [...view.categories] } }));
    await waitFor(() => expect(useStore.getState().snapshot).toBe(updated));
    expect(api.snapshot).toHaveBeenLastCalledWith({ budgetFloor: 2020, light: true });
    expect(api.transactions).not.toHaveBeenCalled();
});

it.each(["reorderCategories", "reorderGroups"] as const)(
    "waits for %s before rebuilding the budget basis",
    async (method) => {
        localStorage.setItem("monori_token", "session");
        vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
        const view = budgetFixture();
        const updated = budgetFixture();
        vi.mocked(api.snapshot)
            .mockResolvedValueOnce(view)
            .mockResolvedValueOnce({ ...view.budgetView!.original, transactions: [tx(1)] })
            .mockResolvedValue(updated);
        let release!: () => void;
        const gate = new Promise<void>((resolve) => {
            release = resolve;
        });
        vi.mocked(api[method]).mockImplementation(async () => {
            await gate;
            return {};
        });
        renderRoute("/budget");
        await screen.findByRole("heading", { name: "Budget" });
        const store = useStore.getState();
        act(() => {
            void (method === "reorderGroups"
                ? store.reorderGroups([2])
                : store.moveCategory(2, 2, [2]));
        });
        await waitFor(() => expect(api[method]).toHaveBeenCalled());
        expect(useStore.getState().snapshot?.budgetView).toBe(view.budgetView);
        release();
        await waitFor(() => expect(useStore.getState().snapshot).toBe(updated));
    },
);

it("does not continue a category move or reload after logout", async () => {
    setPath("/categories");
    localStorage.setItem("monori_token", "session");
    useStore.setState({ snapshot: budgetFixture() });
    const store = useStore.getState();
    vi.mocked(api.patchCategory).mockImplementation(async () => {
        store.logout();
        return {};
    });
    await expect(store.moveCategory(2, 3, [2])).rejects.toThrow("session changed");
    expect(api.reorderCategories).not.toHaveBeenCalled();
    expect(api.snapshot).not.toHaveBeenCalled();
});

it("discards a group reorder queued before logout", async () => {
    setPath("/categories");
    localStorage.setItem("monori_token", "session");
    useStore.setState({ snapshot: budgetFixture() });
    const store = useStore.getState();
    const pending = store.reorderGroups([2]);
    store.logout();
    await pending;
    expect(api.reorderGroups).not.toHaveBeenCalled();
    expect(api.snapshot).not.toHaveBeenCalled();
});

it.each([true, false])(
    "loads the dashboard layout for the current owner (demo: %s)",
    async (demo) => {
        const read = vi.spyOn(localStorage, "getItem");
        try {
            if (demo) atDemo("/demo/dashboard");
            else {
                localStorage.setItem("monori_token", "session");
                vi.mocked(api.dashboardLayout).mockResolvedValue({ revision: 0, items: [] });
                const user = { id: 42, email: "owner@example.com" };
                vi.mocked(api.authMe).mockResolvedValue(user);
                useStore.setState({ user, authChecked: true });
                vi.mocked(api.snapshot).mockResolvedValue({ ...seed(), transactionsTotal: 0 });
            }
            renderRoute(demo ? "/demo/dashboard" : "/dashboard");
            await waitFor(
                () =>
                    expect(read).toHaveBeenCalledWith(
                        `monori.dashboard.layout.v1.${demo ? "demo" : "42"}`,
                    ),
                { timeout: 4000 },
            );
        } finally {
            read.mockRestore();
        }
    },
);

it("continues staged ledger paging on a route that does not need the transaction chunk", async () => {
    const snapshot = seed({ transactions: [tx(2)] });
    const start = vi.fn();
    useStore.setState({
        snapshot: { ...snapshot, transactionsTotal: 2 },
        txProgress: { loaded: 1, total: 2, start },
        user: { id: 1, email: "ledger@example.com" },
        authChecked: true,
        checkAuth: vi.fn(async () => {}),
        load: vi.fn(async () => null),
    });
    renderRoute("/accounts");
    await waitFor(() => expect(start).toHaveBeenCalledTimes(1));
});

it("passes the revision-bearing seed to the older page prefetch", async () => {
    localStorage.setItem("monori_token", "session");
    const view = { ...budgetFixture(), transactionsTotal: 2 };
    const first = { ...view.budgetView!.original, transactions: [tx(2)], transactionsTotal: 2 };
    revisions.set(first, "42");
    vi.mocked(api.snapshot).mockResolvedValueOnce(view).mockResolvedValueOnce(first);
    vi.mocked(api.transactions).mockResolvedValueOnce({ total: 2, rows: [tx(1)] });
    await useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    await waitFor(() => expect(api.transactions).toHaveBeenCalledOnce());
    expect(vi.mocked(api.transactions).mock.calls[0]?.[0]?.snapshot).toBe(first);
});

it("prioritizes the budget response before warming older pages and reuses them on dashboard entry", async () => {
    localStorage.setItem("monori_token", "session");
    const view = { ...budgetFixture(), transactionsTotal: 5002 };
    const first = {
        ...view.budgetView!.original,
        transactions: [tx(5002)],
        transactionsTotal: 5002,
    };
    let show!: () => void;
    vi.mocked(api.snapshot)
        .mockReturnValueOnce(
            new Promise((resolve) => {
                show = () => resolve(view);
            }),
        )
        .mockResolvedValue(first);
    vi.mocked(api.transactions)
        .mockResolvedValueOnce({
            total: 5002,
            rows: Array.from({ length: 5000 }, (_, i) => tx(5001 - i)),
        })
        .mockResolvedValueOnce({ total: 5002, rows: [tx(1)] });
    const opening = useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    expect(api.snapshot).toHaveBeenCalledTimes(1);
    expect(api.transactions).not.toHaveBeenCalled();
    show();
    await opening;
    expect(useStore.getState().snapshot).toBe(view);
    expect(useStore.getState().txProgress).toBeNull();
    await waitFor(() =>
        expect(api.transactions).toHaveBeenCalledWith({ limit: 5000, offset: 5001 }),
    );
    await useStore.getState().load();
    await waitFor(() => expect(useStore.getState().snapshot?.transactions).toHaveLength(5002));
    expect(api.snapshot).toHaveBeenCalledTimes(2);
    expect(api.transactions).toHaveBeenCalledTimes(2);
});

it.each(["failed", "fallback", "superseded"])(
    "does not warm a %s compact budget request",
    async (mode) => {
        localStorage.setItem("monori_token", "session");
        const view = budgetFixture();
        const ledger = { ...view.budgetView!.original, transactions: [], transactionsTotal: 0 };
        let finish!: () => void;
        vi.mocked(api.snapshot)
            .mockImplementationOnce(
                () =>
                    new Promise((resolve, reject) => {
                        finish = () => {
                            if (mode === "failed") reject(new Error("offline"));
                            else resolve(mode === "fallback" ? ledger : view);
                        };
                    }),
            )
            .mockResolvedValue(ledger);
        const opening = useStore.getState().load({ budgetFloor: 2020, prefetch: true });
        if (mode === "superseded") await useStore.getState().load();
        finish();
        const result = await opening;
        expect(api.snapshot).toHaveBeenCalledTimes(mode === "superseded" ? 2 : 1);
        expect(api.transactions).not.toHaveBeenCalled();
        if (mode === "failed") expect(result).toBe("Error: offline");
        else expect(useStore.getState().snapshot).toBe(ledger);
    },
);

it.each(["first", "page", "changed"])(
    "keeps speculative %s failures out of budget and retries on demand",
    async (mode) => {
        localStorage.setItem("monori_token", "session");
        const view = { ...budgetFixture(), transactionsTotal: 2 };
        const first = { ...view.budgetView!.original, transactions: [tx(2)], transactionsTotal: 2 };
        const snapshots = vi.mocked(api.snapshot).mockResolvedValueOnce(view);
        if (mode === "first") snapshots.mockRejectedValueOnce(new Error("offline"));
        snapshots.mockResolvedValue(first);
        vi.mocked(api.transactions)
            .mockRejectedValueOnce(new Error("offline"))
            .mockResolvedValue({ total: 2, rows: [tx(1)] });
        await useStore.getState().load({ budgetFloor: 2020, prefetch: true });
        expect(useStore.getState().snapshot).toBe(view);
        expect(useStore.getState().toast).toBeNull();
        if (mode !== "first") await waitFor(() => expect(api.transactions).toHaveBeenCalled());
        if (mode === "changed") useStore.setState({ snapshot: { ...view, budgets: [] } });
        if (mode === "first")
            vi.mocked(api.transactions)
                .mockReset()
                .mockResolvedValue({ total: 2, rows: [tx(1)] });
        await useStore.getState().load();
        await waitFor(() => expect(useStore.getState().snapshot?.transactions).toHaveLength(2));
        expect(api.snapshot).toHaveBeenCalledTimes(mode === "page" ? 2 : 3);
    },
);

it("stops speculative paging without a total and leaves the inbox quiet", async () => {
    localStorage.setItem("monori_token", "session");
    const view = budgetFixture();
    const first = { ...view.budgetView!.original, transactions: [tx(1)] };
    delete first.transactionsTotal;
    vi.mocked(api.snapshot).mockResolvedValueOnce(view).mockResolvedValueOnce(first);
    await useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    expect(api.snapshot).toHaveBeenCalledTimes(2);
    expect(api.transactions).not.toHaveBeenCalled();
    expect(useStore.getState().toast).toBeNull();
});

it("does not retry a speculative read after logout during handoff", async () => {
    localStorage.setItem("monori_token", "session");
    const view = budgetFixture();
    let fail!: () => void;
    vi.mocked(api.snapshot)
        .mockResolvedValueOnce(view)
        .mockReturnValueOnce(
            new Promise((_, reject) => {
                fail = () => reject(new Error("offline"));
            }),
        );
    const store = useStore.getState();
    await store.load({ budgetFloor: 2020, prefetch: true });
    const switching = store.load();
    store.logout();
    fail();
    expect(await switching).toMatch(/changed during refresh/);
    expect(api.snapshot).toHaveBeenCalledTimes(2);
    expect(api.transactions).not.toHaveBeenCalled();
});

it("opens an exact description draft from a selected ledger row", async () => {
    const rules = await import("./pages/rules/model.js");
    const read = vi.spyOn(rules, "read").mockResolvedValue({ version: 1, revision: 0, rules: [] });
    const stats = vi.spyOn(rules, "stats").mockReturnValue(new Promise(() => {}));
    const preview = vi.spyOn(rules, "preview").mockResolvedValue({ token: "test", rows: [] });
    localStorage.setItem("monori_token", "session");
    const currentUser = { id: 1, email: "test@example.com" };
    vi.mocked(api.authMe).mockResolvedValue(currentUser);
    useStore.setState({ user: currentUser, authChecked: true });
    const snapshot = seed({ transactions: [tx(1, { description: "Corner Bakery" })] });
    vi.mocked(api.snapshot).mockResolvedValue(snapshot);
    const { user } = renderRoute("/transactions");
    await user.click(await screen.findByLabelText("Select transaction 1"));
    await user.click(await screen.findByRole("button", { name: "Create rule" }));
    expect(await screen.findByPlaceholderText("Rule name")).toHaveValue("Corner Bakery");
    expect(screen.getByText("equals")).toBeVisible();
    const input = screen.getByPlaceholderText("Rule name");
    await user.type(input, " draft");
    await user.click(screen.getByRole("link", { name: "Transactions" }));
    await screen.findByLabelText("Select transaction 1");
    expect(screen.queryByRole("heading", { name: "Rules" })).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText("Rule name")).toBe(input);
    expect(input).toHaveValue("Corner Bakery draft");
    await user.click(screen.getByLabelText("Close New rule"));
    expect(screen.queryByPlaceholderText("Rule name")).not.toBeInTheDocument();
    read.mockRestore();
    preview.mockRestore();
    stats.mockRestore();
});

it("opens Rules without the ledger, WASM or preview, then loads the destination on exit", async () => {
    const rules = await import("./pages/rules/model.js");
    const read = vi.spyOn(rules, "read").mockResolvedValue({ version: 1, revision: 0, rules: [] });
    const stats = vi.spyOn(rules, "stats").mockReturnValue(new Promise(() => {}));
    const preview = vi.spyOn(rules, "preview");
    const wasm = vi.spyOn(kernel, "ensureKernelReady");
    vi.mocked(readToken).mockReturnValue("session");
    localStorage.setItem("monori_token", "session");
    const currentUser = { id: 1, email: "test@example.com" };
    vi.mocked(api.authMe).mockResolvedValue(currentUser);
    const context = seed({ transactions: [] });
    useStore.setState({ user: currentUser, authChecked: true, snapshot: null, loading: true });
    vi.mocked(api.rulesContext).mockResolvedValue(context);
    vi.mocked(api.snapshot).mockResolvedValue(context);
    const { user } = renderRoute("/rules");
    expect(await screen.findByText("Run rules")).toBeVisible();
    expect(stats).toHaveBeenCalled();
    expect(preview).not.toHaveBeenCalled();
    expect(wasm).not.toHaveBeenCalled();
    expect(api.snapshot).not.toHaveBeenCalled();
    expect(api.transactions).not.toHaveBeenCalled();
    expect(api.recurring).not.toHaveBeenCalled();
    await user.click(screen.getByRole("link", { name: "Accounts" }));
    await screen.findByRole("heading", { name: "Accounts" });
    expect(api.recurring).toHaveBeenCalledTimes(1);
    expect(api.snapshot).toHaveBeenCalledTimes(1);
    read.mockRestore();
    stats.mockRestore();
    preview.mockRestore();
    wasm.mockRestore();
});

it("keeps the compact budget on entry to Rules and updates it only when leaving after Apply", async () => {
    const rules = await import("./pages/rules/model.js");
    const read = vi.spyOn(rules, "read").mockResolvedValue({ version: 1, revision: 0, rules: [] });
    const stats = vi.spyOn(rules, "stats").mockResolvedValue({
        total: 1,
        covered: 1,
        pending: 1,
        counts: {},
        conflicts: 0,
        conflicting: [],
        suggestions: 0,
    });
    const preview = vi.spyOn(rules, "preview").mockResolvedValue({
        token: "fresh",
        rows: [
            {
                id: 12,
                category: 2,
                comment: "",
                pending: true,
                hits: [],
                tx: {
                    date: "2026-01-03",
                    amount: -555,
                    account_id: 1,
                    currency: "RUB",
                    description: "Groceries",
                    category_id: null,
                },
            },
        ],
    });
    const apply = vi.spyOn(rules, "apply").mockResolvedValue({ updated: 1 });
    localStorage.setItem("monori_token", "session");
    vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
    const view = budgetFixture();
    const refreshed = budgetFixture();
    vi.mocked(api.snapshot)
        .mockResolvedValueOnce(view)
        .mockResolvedValueOnce({ ...view.budgetView!.original, transactions: [tx(1)] })
        .mockResolvedValue(refreshed);
    const { user } = renderRoute("/budget");
    await screen.findByRole("heading", { name: "Budget" });
    await user.click(screen.getByRole("link", { name: "Rules" }));
    const run = await screen.findByText("Run rules");
    expect(api.rulesContext).not.toHaveBeenCalled();
    expect(preview).not.toHaveBeenCalled();
    await user.click(run);
    await user.click(await screen.findByText("Apply 1 change"));
    await screen.findByText("Updated 1 transaction");
    expect(screen.getByText("Run rules")).toBe(run);
    expect(api.snapshot).toHaveBeenCalledTimes(2);
    expect(api.transactions).not.toHaveBeenCalled();
    expect(useStore.getState().snapshot).toBe(view);
    await user.click(screen.getByRole("link", { name: "Budget" }));
    await waitFor(() => expect(useStore.getState().snapshot).toBe(refreshed));
    expect(api.snapshot).toHaveBeenLastCalledWith({ budgetFloor: 2020, light: true });
    read.mockRestore();
    stats.mockRestore();
    preview.mockRestore();
    apply.mockRestore();
});

it.each(["before", "after"])(
    "refreshes Transactions when Apply finishes %s leaving Rules",
    async (timing) => {
        const rules = await import("./pages/rules/model.js");
        const read = vi
            .spyOn(rules, "read")
            .mockResolvedValue({ version: 1, revision: 0, rules: [] });
        const stats = vi.spyOn(rules, "stats").mockReturnValue(new Promise(() => {}));
        const preview = vi.spyOn(rules, "preview").mockResolvedValue({
            token: "fresh",
            rows: [
                {
                    id: 1,
                    category: 2,
                    comment: "done",
                    pending: true,
                    hits: [],
                    tx: {
                        date: "2026-03-05",
                        amount: -1000,
                        account_id: 1,
                        currency: "RUB",
                        description: "Coffee",
                        category_id: null,
                    },
                },
            ],
        });
        let finish!: () => void;
        const apply = vi.spyOn(rules, "apply").mockReturnValue(
            new Promise((resolve) => {
                finish = () => resolve({ updated: 1 });
            }),
        );
        localStorage.setItem("monori_token", "session");
        vi.mocked(api.authMe).mockResolvedValue({ id: 1, email: "test@example.com" });
        const view = budgetFixture();
        const purchase = tx(1, { description: "Coffee", categoryId: null });
        const before = { ...view.budgetView!.original, transactions: [purchase] };
        const after = {
            ...before,
            transactions: [{ ...purchase, categoryId: 2, comment: "done" }],
        };
        vi.mocked(api.snapshot)
            .mockResolvedValueOnce(view)
            .mockResolvedValueOnce(before)
            .mockResolvedValue(after);
        const { user } = renderRoute("/budget");
        await screen.findByRole("heading", { name: "Budget" });
        await waitFor(() => expect(api.snapshot).toHaveBeenCalledTimes(2));
        await user.click(screen.getByRole("link", { name: "Rules" }));
        await user.click(await screen.findByText("Run rules"));
        await user.click(await screen.findByText("Apply 1 change"));
        if (timing === "before") await act(async () => finish());
        expect(api.snapshot).toHaveBeenCalledTimes(2);
        await user.click(screen.getByRole("link", { name: "Transactions" }));
        await screen.findByLabelText("Select transaction 1");
        if (timing === "after") {
            expect(useStore.getState().snapshot).toBe(before);
            await act(async () => finish());
        }
        await waitFor(() => expect(useStore.getState().snapshot).toBe(after));
        expect(screen.getByText("done")).toBeVisible();
        read.mockRestore();
        stats.mockRestore();
        preview.mockRestore();
        apply.mockRestore();
    },
);
