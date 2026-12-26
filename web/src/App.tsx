import AuthPending from "./components/AuthPending.jsx";
import { NewYear } from "./components/NewYear.jsx";
import { localTables } from "./engine/localTable.js";
import { PendingReport } from "./engine/reportWorker.js";
import { api, readToken } from "./api.js";
import { ensureKernelReady, historyIncomplete } from "./engine/kernel.js";
import {
    Suspense,
    lazy,
    memo,
    useEffectEvent,
    useEffect,
    useLayoutEffect,
    useMemo,
    useRef,
    useState,
} from "react";
import { Navigate, NavLink, useNavigate, useLocation } from "react-router-dom";
import PageLoader from "./components/PageLoader.jsx";
import {
    ChartColumn,
    ListUl,
    Tags,
    LayoutHeaderCellsLarge,
    ChevronLeft,
    ChevronRight,
    Gear,
    Wallet,
    ChartLine,
    Receipt,
    ChartPie,
    ClockArrowRotateLeft,
    SlidersVertical,
    Book,
    Bug,
    PersonGear,
} from "@gravity-ui/icons";
import { watchChanges } from "./live.js";
import { useStore, isDemo, refreshLive, invalidateWarmedLedger } from "./store.js";
import { showRecurringReminders, showToast } from "./ui/notify.js";
import { computeRange, budgetYears } from "./engine/budget.js";
import RulesPage from "./pages/rules/RulesPage.jsx";
import BudgetPage from "./pages/BudgetPage.jsx";
import BudgetBootstrap from "./components/BudgetBootstrap.js";

// the whole d3/charts stack is only used here — keep it out of the entry chunk
const loadDashboard = () => import("./pages/DashboardLayout.jsx");
function warmDashboard() {
    void loadDashboard().catch(() => undefined);
}
const ColdDashboardPage = memo(lazy(loadDashboard));
type DashboardRoute =
    Awaited<ReturnType<typeof loadDashboard>> | { default: typeof ColdDashboardPage } | null;
const AdminPage = lazy(() => import("./pages/AdminPage.jsx"));
const loadTransactions = () => import("./pages/TransactionsPage.jsx");
const ColdTransactionsPage = lazy(loadTransactions);
import AccountsPage from "./pages/AccountsPage.jsx";
const RecurringPage = lazy(() => import("./pages/RecurringPage.jsx"));
const CategoriesPage = lazy(() => import("./pages/CategoriesPage.jsx"));
const loadSettings = () => import("./pages/SettingsPage.jsx");
const SettingsPage = lazy(loadSettings);
import TabHost from "./components/TabHost.jsx";
import NotFound from "./components/NotFound.jsx";
import type { Snapshot, ThemePreference } from "./types.js";

type Page =
    | "budget"
    | "dashboard"
    | "transactions"
    | "recurring"
    | "accounts"
    | "categories"
    | "rules"
    | "settings"
    | "admin";
type MainPage = Exclude<Page, "settings" | "admin">;

const NAV: Array<{ id: MainPage; title: string; icon: typeof LayoutHeaderCellsLarge }> = [
    { id: "budget", title: "Budget", icon: LayoutHeaderCellsLarge },
    { id: "dashboard", title: "Dashboard", icon: ChartColumn },
    { id: "transactions", title: "Transactions", icon: ListUl },
    { id: "recurring", title: "Recurring", icon: ClockArrowRotateLeft },
    { id: "accounts", title: "Accounts", icon: Wallet },
    { id: "rules", title: "Rules", icon: SlidersVertical },
    { id: "categories", title: "Categories", icon: Tags },
];

// planned destinations from the roadmap — shown disabled until their issue ships
const SOON = [
    { title: "Net worth", icon: ChartLine, issue: 19 },
    { title: "Debts & loans", icon: Receipt, issue: 20 },
    { title: "Reports", icon: ChartPie, issue: 18 },
    { title: "Import history", icon: ClockArrowRotateLeft, issue: 22 },
];

// the sidebar's bug button opens a pre-labelled GitHub issue carrying the
// skeleton a usable report needs, so the reporter is not staring at an empty box
const REPORT_BUG_URL = `https://github.com/alchemmist/monori/issues/new?labels=bug&body=${encodeURIComponent(
    "**What happened**\n\n\n**What I expected**\n\n\n**Steps to reproduce**\n\n1. \n",
)}`;

// where the budget chain starts for an account with nothing in it yet; with data,
// budgetYears reads the real one off the snapshot

const DEFAULT_FIRST_YEAR = 2020;

const PAGE_PATHS: Record<Page, string> = {
    budget: "/budget",
    dashboard: "/dashboard",
    transactions: "/transactions",
    recurring: "/recurring",
    accounts: "/accounts",
    categories: "/categories",
    rules: "/rules",
    settings: "/settings",
    admin: "/admin",
};

const PAGE_ENTRIES: Array<[Page, string]> = [
    ["budget", PAGE_PATHS.budget],
    ["dashboard", PAGE_PATHS.dashboard],
    ["transactions", PAGE_PATHS.transactions],
    ["recurring", PAGE_PATHS.recurring],
    ["accounts", PAGE_PATHS.accounts],
    ["rules", PAGE_PATHS.rules],
    ["categories", PAGE_PATHS.categories],
    ["settings", PAGE_PATHS.settings],
    ["admin", PAGE_PATHS.admin],
];

function pageFromPath(pathname: string): Page | null {
    const path = pathname.startsWith("/demo") ? pathname.slice("/demo".length) || "/" : pathname;
    // Stryker disable next-line ConditionalExpression: searching PAGE_ENTRIES for "/" also returns null
    if (path === "/") return null;
    const entry = PAGE_ENTRIES.find(([, route]) => route === path);
    return entry?.[0] ?? null;
}

export default function App({
    theme,
    onThemeChange,
}: {
    theme: ThemePreference;
    onThemeChange: (value: ThemePreference) => void;
}) {
    const location = useLocation();
    const navigate = useNavigate();
    const snapshot = useStore((s) => s.snapshot);
    const loading = useStore((s) => s.loading);
    const txProgress = useStore((s) => s.txProgress);
    const error = useStore((s) => s.error);
    const load = useStore((s) => s.load);
    const toast = useStore((s) => s.toast);
    const user = useStore((s) => s.user);
    const authChecked = useStore((s) => s.authChecked);
    const checkAuth = useStore((s) => s.checkAuth);
    const openTab = useStore((s) => s.openTab);
    const demo = isDemo();
    const cursor = useStore((s) => s.cursor);
    const kernelPending = useStore((s) => s.kernelPending);
    const page = pageFromPath(location.pathname);
    const hasLedgerTabs = useStore((s) => s.tabs.length !== 0);
    const rulesOnly = page === "rules" && !demo && !hasLedgerTabs;
    useEffect(() => {
        if (!rulesOnly && !demo && user && cursor != null) return watchChanges(cursor, refreshLive);
        return undefined;
    }, [demo, user, cursor, rulesOnly]);
    const [bannerHidden, setBannerHidden] = useState(false);
    const basePath = demo ? "/demo" : "";
    // Keep cold-entry staging; warm navigation must not pay its Suspense throttle.
    const [dashboardRoute, setDashboardRoute] = useState<DashboardRoute>(() =>
        page === "dashboard" ? { default: ColdDashboardPage } : null,
    );
    const [transactionsRoute, setTransactionsRoute] = useState<
        | Awaited<ReturnType<typeof loadTransactions>>
        | { default: typeof ColdTransactionsPage }
        | { error: unknown }
        | null
    >(() => (page === "transactions" ? { default: ColdTransactionsPage } : null));
    useEffect(() => {
        // Warm route chunks while the ledger loads. React.lazy handles render-time errors.
        if (page === "settings") void Promise.allSettled([loadSettings()]);
        if (page === "dashboard" && dashboardRoute === null) {
            void loadDashboard().then(setDashboardRoute, () =>
                setDashboardRoute({ default: ColdDashboardPage }),
            );
        }
        if (page === "transactions") {
            const pending = loadTransactions();
            if (transactionsRoute === null) {
                void pending.then(
                    (module) => setTransactionsRoute(module),
                    (reason: unknown) => setTransactionsRoute({ error: reason }),
                );
            } else void Promise.allSettled([pending]);
        }
    }, [dashboardRoute, page, transactionsRoute]);

    const warmKernel = useEffectEvent(() => {
        if (rulesOnly) return;
        // The snapshot load also awaits the kernel and handles initialization errors.
        const token = readToken();
        if (!isDemo() && token != null && token !== "") void ensureKernelReady();
    });
    useEffect(() => {
        warmKernel();
        void checkAuth();
    }, [checkAuth]);

    const [ruleTabsOpen, setRuleTabsOpen] = useState(false);
    const compactRoute =
        page === "budget" ||
        location.pathname === "/" ||
        page === "settings" ||
        page === "categories" ||
        page === "admin";
    const initialLoad = useEffectEvent((entering = false) =>
        load(
            compactRoute && !hasLedgerTabs
                ? {
                      budgetFloor: DEFAULT_FIRST_YEAR,
                      prefetch: entering && (page === "budget" || location.pathname === "/"),
                  }
                : page === "transactions"
                  ? { ledgerEntry: true }
                  : {},
        ),
    );
    const deferredLoad = useRef(false);
    // A rules write may finish after navigation, even after the workspace unmounts.
    const deferRulesRefresh = useRef(rulesOnly);
    useLayoutEffect(() => {
        deferRulesRefresh.current = rulesOnly;
    }, [rulesOnly]);
    const enter = useEffectEvent(async () => {
        deferredLoad.current = rulesOnly;
        if (rulesOnly) return;
        if (!demo) {
            if (!user) return;
            const { dueReminderIds } = await api.recurring().catch(() => ({ dueReminderIds: [] }));
            if (useStore.getState().user?.id !== user.id) return;
            showRecurringReminders(dueReminderIds.length);
        }
        await initialLoad(true);
    });
    useEffect(() => {
        void enter();
    }, [load, user?.id]);

    useEffect(() => {
        if (!demo && !user) return;
        const pending = useStore.getState().toast;
        if (pending) {
            useStore.setState({ toast: null });
            showToast(pending);
        }
    }, [toast, demo, user]);

    const { firstYear, lastYear } = useMemo(
        () => budgetYears(snapshot, DEFAULT_FIRST_YEAR, new Date().getFullYear()),
        [snapshot],
    );

    // A complete budget basis is not a ledger. Never mount other consumers against it.
    const view = snapshot?.budgetView;
    const needsLedger = view != null && (!compactRoute || hasLedgerTabs);
    const invalidView =
        snapshot != null &&
        view != null &&
        (firstYear !== view.start ||
            view.original.categories !== snapshot.categories ||
            view.original.groups !== snapshot.groups ||
            view.original.accounts !== snapshot.accounts ||
            view.original.transactions !== snapshot.transactions ||
            view.original.transfers !== snapshot.transfers);
    const resume = snapshot && localTables.get(snapshot);
    const needsHistory = page === "budget" || page === "dashboard" || page === "accounts";
    // Category usage counts and editor tabs need history. Settings and its
    // session controls must stay reachable even when a tab cannot hydrate.
    const leaveWindow =
        !rulesOnly && !!resume && (needsHistory || page === "categories" || hasLedgerTabs);
    const blockPage = leaveWindow && page !== "settings" && page !== "admin";
    useEffect(() => {
        if (leaveWindow && !resume.failed) void resume.resume();
    }, [resume, leaveWindow]);
    const reloadView = !rulesOnly && (needsLedger || invalidView);
    useEffect(() => {
        if (rulesOnly || !user) return;
        if (deferredLoad.current && !snapshot) {
            void enter();
        } else if (deferredLoad.current || (reloadView && error == null)) {
            deferredLoad.current = false;
            void initialLoad();
        }
    }, [rulesOnly, reloadView, needsLedger, user, load, error, snapshot]);
    const incomplete =
        !rulesOnly && snapshot != null && (reloadView || (!view && historyIncomplete(snapshot)));
    const TransactionsPage =
        transactionsRoute && "default" in transactionsRoute ? transactionsRoute.default : null;

    if (!isDemo() && !authChecked) {
        return <AuthPending />;
    }
    if (!demo && !user) {
        if (location.pathname === "/") return <Navigate to="/welcome" replace />;
        return <Navigate to="/login" state={{ from: location }} replace />;
    }
    if (location.pathname === "/" || location.pathname === "/demo") {
        return (
            <>
                <PageLoader />
                <Navigate to={`${basePath}/budget`} replace />
            </>
        );
    }
    if (page == null) return <NotFound />;
    if (page === "admin" && user?.isAdmin !== true) return <NotFound />;
    if (!rulesOnly && loading && page !== "transactions") {
        return <PageLoader />;
    }
    if (!rulesOnly && error != null && error !== "") {
        return (
            <div
                style={{
                    display: "grid",
                    placeItems: "center",
                    height: "100vh",
                    color: "var(--m-expense)",
                }}
            >
                Failed to load data: {error}
            </div>
        );
    }

    if (page === "transactions" && transactionsRoute && "error" in transactionsRoute)
        throw transactionsRoute.error;
    const waiting =
        page === "transactions" ? (
            <div className="tx-ledger" aria-busy="true">
                <div className="budget-toolbar tx-toolbar">
                    <h1 className="page-title" style={{ margin: 0 }}>
                        Transactions
                    </h1>
                </div>
            </div>
        ) : (
            <PageLoader />
        );
    return (
        <div className="layout">
            <NewYear />
            <Sidebar page={page} basePath={basePath} />
            <main className="content" tabIndex={-1}>
                {demo && !bannerHidden && (
                    <div className="demo-banner">
                        <span className="demo-banner__badge">Demo</span>
                        <span>Sample data — changes aren’t saved.</span>
                        <button
                            type="button"
                            className="demo-banner__hide"
                            onClick={() => setBannerHidden(true)}
                        >
                            hide
                        </button>
                        <a
                            className="demo-banner__link"
                            href="https://github.com/alchemmist/monori"
                            target="_blank"
                            rel="noreferrer"
                        >
                            View on GitHub →
                        </a>
                    </div>
                )}
                {page === "rules" ? null : blockPage && resume.failed ? (
                    <button onClick={() => void resume.resume()}>Retry loading history</button>
                ) : loading || reloadView || blockPage || !snapshot ? (
                    waiting
                ) : kernelPending ? (
                    page === "budget" && view?.initial ? (
                        <BudgetBootstrap snapshot={snapshot} initial={view.initial} />
                    ) : (
                        waiting
                    )
                ) : (
                    <Suspense fallback={waiting}>
                        {txProgress?.start && (page !== "transactions" || TransactionsPage) && (
                            <BeginPaging start={txProgress.start} />
                        )}
                        {needsHistory && page !== "accounts" && txProgress && <PageLoader />}
                        {needsHistory && incomplete && !txProgress && (
                            <p role="alert">
                                Transaction history is incomplete. Reload to calculate balances.
                            </p>
                        )}
                        {!txProgress &&
                            !incomplete &&
                            (page === "budget" || page === "dashboard") && (
                                <Projection
                                    dashboardRoute={dashboardRoute}
                                    snapshot={snapshot}
                                    page={page}
                                    owner={demo ? "demo" : String(user?.id)}
                                    firstYear={firstYear}
                                    lastYear={lastYear}
                                />
                            )}
                        {page === "transactions" &&
                            (TransactionsPage ? (
                                <TransactionsPage
                                    key={location.key}
                                    createRule={(ids) =>
                                        void navigate("/rules", { state: { ruleIds: ids } })
                                    }
                                />
                            ) : (
                                waiting
                            ))}
                        {page === "accounts" && (!incomplete || txProgress) && (
                            <AccountsPage key={user?.id} />
                        )}
                        {page === "recurring" && <RecurringPage key={user?.id} />}
                        {page === "categories" && <CategoriesPage />}
                        {page === "admin" && user?.isAdmin === true && <AdminPage />}
                        {page === "settings" && (
                            <SettingsPage
                                theme={theme}
                                onThemeChange={onThemeChange}
                                onMigrate={() => openTab("migrate", {}, "migrate")}
                            />
                        )}
                    </Suspense>
                )}
                {/* Route chunks may suspend; keep open rule editors outside that boundary. */}
                {(page === "rules" || ruleTabsOpen) && !demo && (
                    <Suspense fallback={waiting}>
                        <RulesPage
                            key={user?.id}
                            snapshot={snapshot}
                            active={page === "rules"}
                            onTabsChange={setRuleTabsOpen}
                            onLedgerChange={() => {
                                if (useStore.getState().user?.id !== user?.id) return;
                                invalidateWarmedLedger();
                                if (deferRulesRefresh.current) deferredLoad.current = true;
                                else void load({ preserveView: true });
                            }}
                        />
                    </Suspense>
                )}
            </main>
            {!loading && !kernelPending && !reloadView && !leaveWindow && <TabHost />}
        </div>
    );
}

function Projection({
    dashboardRoute,
    snapshot,
    page,
    owner,
    firstYear,
    lastYear,
}: {
    snapshot: Snapshot;
    page: "budget" | "dashboard";
    dashboardRoute: DashboardRoute;
    owner: string;
    firstYear: number;
    lastYear: number;
}) {
    const projection = useMemo(() => {
        try {
            const view = snapshot.budgetView;
            if (view?.initial && snapshot.budgets === view.original.budgets)
                return { results: view.initial.results };
            return { results: computeRange(snapshot, firstYear, view?.initial?.year ?? lastYear) };
        } catch (reason) {
            if (reason instanceof PendingReport) throw reason;
            if (String(reason).includes("currency_mismatch")) {
                return { message: "Budget and analytics require accounts in one currency." };
            }
            return { message: "Cannot calculate this ledger. Check the transactions and reload." };
        }
    }, [snapshot, firstYear, lastYear]);
    if (!projection.results) return <p role="alert">{projection.message}</p>;
    const props = { results: projection.results, firstYear, lastYear };
    const DashboardPage = dashboardRoute?.default;
    return page === "budget" ? (
        <BudgetPage {...props} />
    ) : DashboardPage ? (
        <DashboardPage key={owner} owner={owner} {...props} />
    ) : (
        <PageLoader />
    );
}

function BeginPaging({ start }: { start: () => void }) {
    useEffect(start, [start]);
    return null;
}

function Sidebar({ page, basePath }: { page: Page; basePath: string }) {
    const user = useStore((s) => s.user);
    const [collapsed, setCollapsed] = useState(
        () => localStorage.getItem("sidebar_collapsed") === "1",
    );
    const navRef = useRef<HTMLElement>(null);
    const startWidth = useRef(0);
    const [railLayout, setRailLayout] = useState(collapsed);
    const toggleSidebar = () => {
        startWidth.current = navRef.current!.getBoundingClientRect().width;
        localStorage.setItem("sidebar_collapsed", collapsed ? "0" : "1");
        setCollapsed(!collapsed);
    };

    // Keep chart containers at their previous width until the slide finishes.
    useLayoutEffect(() => {
        const from = startWidth.current;
        startWidth.current = 0;
        if (!from) return;
        const nav = navRef.current!;
        const content = nav.nextElementSibling!;
        const to = nav.getBoundingClientRect().width;
        const origin = content.getBoundingClientRect().left - nav.getBoundingClientRect().left;
        if (from === to || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
            setRailLayout(collapsed);
            return;
        }
        const timing = {
            duration: 200,
            easing: "cubic-bezier(.22,.61,.36,1)",
            fill: "both" as const,
        };
        const rail = nav.animate([{ width: `${from}px` }, { width: `${to}px` }], timing);
        const pageMotion = content.animate(
            [from, to].map((width) => ({ transform: `translateX(${width - origin}px)` })),
            timing,
        );
        const stop = () => {
            rail.onfinish = null;
            rail.cancel();
            pageMotion.cancel();
        };
        rail.onfinish = () => {
            setRailLayout(collapsed);
            if (railLayout === collapsed) stop();
        };
        return stop;
    }, [collapsed, railLayout]);

    return (
        <nav
            ref={navRef}
            data-rail={railLayout}
            className={`sidebar ${collapsed ? "sidebar_collapsed" : ""}`}
        >
            <div className="sidebar__head">
                <div className="sidebar__logo" title="monori">
                    <span className="sidebar__logo-mark">も</span>
                    <span className="sidebar__logo-tail">
                        の<span>り</span>
                    </span>
                </div>
            </div>
            {NAV.filter((item) => item.id !== "rules" || !basePath).map(
                ({ id, title, icon: Icon }) => (
                    <NavLink
                        key={id}
                        to={`${basePath}${PAGE_PATHS[id]}`}
                        onPointerEnter={id === "dashboard" ? warmDashboard : undefined}
                        onFocus={id === "dashboard" ? warmDashboard : undefined}
                        className={({ isActive }) =>
                            `sidebar__item ${isActive ? "sidebar__item_active" : ""}`
                        }
                        title={collapsed ? title : undefined}
                    >
                        <Icon width={16} height={16} />
                        <span className="sidebar__label">{title}</span>
                    </NavLink>
                ),
            )}

            <div className="sidebar__gap" />
            {SOON.map(({ title, icon: Icon }) => (
                <div
                    key={title}
                    className="sidebar__item sidebar__item_soon"
                    aria-disabled="true"
                    title={collapsed ? `${title} — in development` : "In development"}
                >
                    <Icon width={16} height={16} />
                    <span className="sidebar__label">{title}</span>
                </div>
            ))}

            <div className="sidebar__bottom">
                {user?.isAdmin === true && (
                    <NavLink
                        className={`sidebar__item ${page === "admin" ? "sidebar__item_active" : ""}`}
                        to={`${basePath}${PAGE_PATHS.admin}`}
                        title={collapsed ? "Admin" : undefined}
                    >
                        <PersonGear width={16} height={16} />
                        <span className="sidebar__label">Admin</span>
                    </NavLink>
                )}
                <a
                    className="sidebar__item"
                    href="/docs"
                    target="_blank"
                    rel="noreferrer"
                    title={collapsed ? "Docs" : undefined}
                >
                    <Book width={16} height={16} />
                    <span className="sidebar__label">Docs</span>
                </a>
                <a
                    className="sidebar__item"
                    href={REPORT_BUG_URL}
                    target="_blank"
                    rel="noreferrer"
                    title="Report a bug on GitHub"
                >
                    <Bug width={16} height={16} />
                    <span className="sidebar__label">Report a bug</span>
                </a>
                <NavLink
                    to={`${basePath}${PAGE_PATHS.settings}`}
                    className={({ isActive }) =>
                        `sidebar__item ${isActive ? "sidebar__item_active" : ""}`
                    }
                    title={collapsed ? "Settings" : user?.email}
                >
                    <Gear width={16} height={16} />
                    <span className="sidebar__label">Settings</span>
                </NavLink>
                <button
                    className="sidebar__collapse"
                    onClick={toggleSidebar}
                    title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
                    aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
                >
                    {collapsed ? (
                        <ChevronRight width={16} height={16} />
                    ) : (
                        <ChevronLeft width={16} height={16} />
                    )}
                </button>
            </div>
        </nav>
    );
}
