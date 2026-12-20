import { historyIncomplete } from "./engine/kernel.js";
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
import { Navigate, NavLink, useLocation } from "react-router-dom";
import { Loader } from "@mantine/core";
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
import { useStore, isDemo, refreshLive } from "./store.js";
import { showToast } from "./ui/notify.js";
import { computeRange, budgetYears } from "./engine/budget.js";
import BudgetPage from "./pages/BudgetPage.jsx";

// the whole d3/charts stack is only used here — keep it out of the entry chunk
const loadDashboard = () => import("./pages/DashboardPage.jsx");
const loadAnalytics = () => import("./pages/AnalyticsPage.jsx");
const DashboardPage = memo(lazy(loadDashboard));
const AnalyticsPage = memo(lazy(loadAnalytics));
const AdminPage = lazy(() => import("./pages/AdminPage.jsx"));
const loadTransactions = () => import("./pages/TransactionsPage.jsx");
const TransactionsPage = lazy(loadTransactions);
import AccountsPage from "./pages/AccountsPage.jsx";
const CategoriesPage = lazy(() => import("./pages/CategoriesPage.jsx"));
const SettingsPage = lazy(() => import("./pages/SettingsPage.jsx"));
import TabHost from "./components/TabHost.jsx";
import NotFound from "./components/NotFound.jsx";
import type { ThemePreference } from "./types.js";

type Page =
    "budget" | "dashboard" | "transactions" | "accounts" | "categories" | "settings" | "admin";
type MainPage = Exclude<Page, "settings" | "admin">;

const NAV: Array<{ id: MainPage; title: string; icon: typeof LayoutHeaderCellsLarge }> = [
    { id: "budget", title: "Budget", icon: LayoutHeaderCellsLarge },
    { id: "dashboard", title: "Dashboard", icon: ChartColumn },
    { id: "transactions", title: "Transactions", icon: ListUl },
    { id: "accounts", title: "Accounts", icon: Wallet },
    { id: "categories", title: "Categories", icon: Tags },
];

// planned destinations from the roadmap — shown disabled until their issue ships
const SOON = [
    { title: "Net worth", icon: ChartLine, issue: 19 },
    { title: "Debts & loans", icon: Receipt, issue: 20 },
    { title: "Reports", icon: ChartPie, issue: 18 },
    { title: "Import history", icon: ClockArrowRotateLeft, issue: 22 },
    { title: "Rules", icon: SlidersVertical, issue: 21 },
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
    accounts: "/accounts",
    categories: "/categories",
    settings: "/settings",
    admin: "/admin",
};

const PAGE_ENTRIES: Array<[Page, string]> = [
    ["budget", PAGE_PATHS.budget],
    ["dashboard", PAGE_PATHS.dashboard],
    ["transactions", PAGE_PATHS.transactions],
    ["accounts", PAGE_PATHS.accounts],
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
    useEffect(() => {
        if (!demo && user && cursor != null) return watchChanges(cursor, refreshLive);
        return undefined;
    }, [demo, user, cursor]);
    const [bannerHidden, setBannerHidden] = useState(false);
    const basePath = demo ? "/demo" : "";
    const page = pageFromPath(location.pathname);
    useEffect(() => {
        // Warm route chunks while the ledger loads. React.lazy handles render-time errors.
        if (page === "dashboard") void Promise.allSettled([loadDashboard(), loadAnalytics()]);
        if (page === "transactions") void Promise.allSettled([loadTransactions()]);
    }, [page]);

    useEffect(() => {
        void checkAuth();
    }, [checkAuth]);

    const hasTabs = useStore((s) => s.tabs.length !== 0);
    const budgetRoute = page === "budget" || location.pathname === "/";
    const initialLoad = useEffectEvent(() =>
        load(budgetRoute && !hasTabs ? { budgetFloor: DEFAULT_FIRST_YEAR } : {}),
    );
    useEffect(() => {
        if (isDemo() || user) void initialLoad();
    }, [load, user]);

    useEffect(() => {
        if (toast) showToast(toast);
    }, [toast]);

    const { firstYear, lastYear } = useMemo(
        () => budgetYears(snapshot, DEFAULT_FIRST_YEAR, new Date().getFullYear()),
        [snapshot],
    );

    // A complete budget basis is not a ledger. Never mount other consumers against it.
    const view = snapshot?.budgetView;
    const needsLedger = view != null && (!budgetRoute || hasTabs);
    const invalidView =
        snapshot != null &&
        view != null &&
        (firstYear !== view.start ||
            view.original.categories !== snapshot.categories ||
            view.original.groups !== snapshot.groups ||
            view.original.accounts !== snapshot.accounts ||
            view.original.transactions !== snapshot.transactions ||
            view.original.transfers !== snapshot.transfers);
    const reloadView = needsLedger || invalidView;
    useEffect(() => {
        if (user && reloadView && error == null)
            void load(needsLedger ? {} : { budgetFloor: DEFAULT_FIRST_YEAR });
    }, [reloadView, needsLedger, user, load, error]);
    const incomplete = snapshot != null && (reloadView || (!view && historyIncomplete(snapshot)));
    const projection = useMemo(() => {
        if (!snapshot || txProgress || incomplete || (page !== "budget" && page !== "dashboard"))
            return null;
        try {
            return { results: computeRange(snapshot, firstYear, lastYear) };
        } catch (reason) {
            const message = String(reason).includes("currency_mismatch")
                ? "Budget and analytics require accounts in one currency."
                : "Cannot calculate this ledger. Check the transactions and reload.";
            return { message };
        }
    }, [snapshot, txProgress, incomplete, page, firstYear, lastYear]);
    const results = projection?.results;

    if (!isDemo() && !authChecked) {
        return (
            <div style={{ display: "grid", placeItems: "center", height: "100vh" }}>
                <Loader size="lg" type="bars" />
            </div>
        );
    }
    if (!demo && !user) {
        if (location.pathname === "/") return <Navigate to="/welcome" replace />;
        return <Navigate to="/login" state={{ from: location }} replace />;
    }
    if (location.pathname === "/" || location.pathname === "/demo") {
        return <Navigate to={`${basePath}/budget`} replace />;
    }
    if (page == null) return <NotFound />;
    if (page === "admin" && user?.isAdmin !== true) return <NotFound />;
    if (loading || (reloadView && error == null)) {
        return (
            <div style={{ display: "grid", placeItems: "center", height: "100vh" }}>
                <Loader size="lg" type="bars" />
            </div>
        );
    }
    if (error != null && error !== "") {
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

    return (
        <div className="layout">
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
                {projection?.message != null && <p role="alert">{projection.message}</p>}
                {incomplete &&
                    !txProgress &&
                    (page === "budget" || page === "dashboard" || page === "accounts") && (
                        <p role="alert">
                            Transaction history is incomplete. Reload to calculate balances.
                        </p>
                    )}
                {page === "budget" &&
                    (txProgress ? (
                        <DerivedDataLoadscreen progress={txProgress} />
                    ) : !results ? null : (
                        <BudgetPage results={results} firstYear={firstYear} lastYear={lastYear} />
                    ))}
                {page === "dashboard" && txProgress && (
                    <DerivedDataLoadscreen progress={txProgress} />
                )}
                {page === "dashboard" && !txProgress && results && (
                    <Suspense
                        fallback={
                            <div style={{ display: "grid", placeItems: "center", height: "60vh" }}>
                                <Loader size="lg" type="bars" />
                            </div>
                        }
                    >
                        <DashboardPage firstYear={firstYear} lastYear={lastYear} />
                        <AnalyticsPage
                            results={results}
                            firstYear={firstYear}
                            lastYear={lastYear}
                        />
                    </Suspense>
                )}
                {page === "transactions" && (
                    <Suspense fallback={<Loader size="lg" type="bars" />}>
                        <TransactionsPage key={location.key} />
                    </Suspense>
                )}
                {page === "accounts" && txProgress && (
                    <DerivedDataLoadscreen progress={txProgress} />
                )}
                {page === "accounts" && !txProgress && !incomplete && <AccountsPage />}
                {page === "categories" && (
                    <Suspense fallback={<Loader size="lg" type="bars" />}>
                        <CategoriesPage />
                    </Suspense>
                )}
                {page === "admin" && user?.isAdmin === true && (
                    <Suspense
                        fallback={
                            <div style={{ display: "grid", placeItems: "center", height: "60vh" }}>
                                <Loader size="lg" type="bars" />
                            </div>
                        }
                    >
                        <AdminPage />
                    </Suspense>
                )}
                {page === "settings" && (
                    <Suspense fallback={<Loader size="lg" type="bars" />}>
                        <SettingsPage
                            theme={theme}
                            onThemeChange={onThemeChange}
                            onMigrate={() => openTab("migrate", {}, "migrate")}
                        />
                    </Suspense>
                )}
            </main>
            <TabHost />
        </div>
    );
}

function DerivedDataLoadscreen({ progress }: { progress: { loaded: number; total: number } }) {
    const percent = progress.total ? Math.round((progress.loaded / progress.total) * 100) : 0;
    return (
        <div className="derived-loadscreen">
            <Loader size="lg" type="bars" />
            <div className="derived-loadscreen__title">Calculating your budget…</div>
            <div
                className="derived-loadscreen__progress"
                role="progressbar"
                aria-label="Loading transactions"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={percent}
            >
                Loading transactions · {percent}%
            </div>
        </div>
    );
}

function Sidebar({ page, basePath }: { page: Page; basePath: string }) {
    const user = useStore((s) => s.user);
    const [collapsed, setCollapsed] = useState(
        () => localStorage.getItem("sidebar_collapsed") === "1",
    );
    const navRef = useRef<HTMLElement>(null);
    const startWidth = useRef(0);
    const toggleSidebar = () => {
        startWidth.current = navRef.current!.getBoundingClientRect().width;
        localStorage.setItem("sidebar_collapsed", collapsed ? "0" : "1");
        setCollapsed(!collapsed);
    };

    // Grid commits the final content width once. Animate only the narrow nav's
    // layout and visually interpolate the page from its previous bounds.
    useLayoutEffect(() => {
        const from = startWidth.current;
        startWidth.current = 0;
        if (!from || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

        const nav = navRef.current!;
        const content = nav.nextElementSibling!;
        const to = nav.getBoundingClientRect().width;
        const width = content.getBoundingClientRect().width;
        if (!width || from === to) return;
        const timing = { duration: 210, easing: "cubic-bezier(.35,.15,.25,1)" };
        const rail = nav.animate([{ width: `${from}px` }, { width: `${to}px` }], timing);
        const pageMotion = content.animate(
            [{ transform: `scaleX(${(width + to - from) / width})` }, { transform: "scaleX(1)" }],
            timing,
        );
        // Let chart ResizeObservers finish before advancing the animation clock.
        rail.pause();
        pageMotion.pause();
        let framesLeft = 2;
        function playWhenReady() {
            if (framesLeft-- > 0) {
                frame = requestAnimationFrame(playWhenReady);
                return;
            }
            rail.play();
            pageMotion.play();
        }
        let frame = requestAnimationFrame(playWhenReady);
        return () => {
            cancelAnimationFrame(frame);
            rail.cancel();
            pageMotion.cancel();
        };
    }, [collapsed]);

    return (
        <nav ref={navRef} className={`sidebar ${collapsed ? "sidebar_collapsed" : ""}`}>
            <div className="sidebar__head">
                <div className="sidebar__logo" title="monori">
                    <span className="sidebar__logo-mark">も</span>
                    <span className="sidebar__logo-tail">
                        の<span>り</span>
                    </span>
                </div>
            </div>
            {NAV.map(({ id, title, icon: Icon }) => (
                <NavLink
                    key={id}
                    to={`${basePath}${PAGE_PATHS[id]}`}
                    className={({ isActive }) =>
                        `sidebar__item ${isActive ? "sidebar__item_active" : ""}`
                    }
                    title={collapsed ? title : undefined}
                >
                    <Icon width={16} height={16} />
                    <span className="sidebar__label">{title}</span>
                </NavLink>
            ))}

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
