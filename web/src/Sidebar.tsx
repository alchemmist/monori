import { Tooltip } from "@mantine/core";
import { demoSession } from "./demo/session.js";
import { useLayoutEffect, useRef, useState } from "react";
import { useMediaQuery } from "@mantine/hooks";
import { NavLink } from "react-router-dom";

import {
    Ellipsis,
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

import { useStore } from "./store.js";

function warmDashboard() {
    void import("./pages/DashboardLayout.jsx").catch(() => undefined);
}
export type Page =
    | "budget"
    | "dashboard"
    | "transactions"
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

export const PAGE_PATHS: Record<Page, string> = {
    budget: "/budget",
    dashboard: "/dashboard",
    transactions: "/transactions",
    accounts: "/accounts",
    categories: "/categories",
    rules: "/rules",
    settings: "/settings",
    admin: "/admin",
};

export function Sidebar({ page, basePath }: { page: Page; basePath: string }) {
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

    const asOf = useStore((s) => s.snapshot?.demoAsOf);
    const sample = `Sample data${asOf != null ? ` as of ${asOf}` : ""}`;
    const access =
        demoSession()?.writable === true
            ? "Edits last only for this session."
            : "This demo is read-only.";
    const mobile = useMediaQuery("(max-width: 760px)");
    const links = NAV.filter(
        (item) => item.id !== "rules" || !basePath || demoSession()?.writable === true,
    ).map(({ id, title, icon: Icon }) => (
        <NavLink
            key={id}
            to={`${basePath}${PAGE_PATHS[id]}`}
            onPointerEnter={id === "dashboard" ? warmDashboard : undefined}
            onFocus={id === "dashboard" ? warmDashboard : undefined}
            className={({ isActive }) => `sidebar__item ${isActive ? "sidebar__item_active" : ""}`}
            title={collapsed ? title : undefined}
        >
            <Icon width={16} height={16} />
            <span className="sidebar__label">{title}</span>
        </NavLink>
    ));
    const moreActive = !NAV.slice(0, 4).some(({ id }) => id === page);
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
            {mobile ? links.slice(0, 4) : links}
            {mobile && (
                <button
                    type="button"
                    className={`sidebar__item ${moreActive ? "sidebar__item_active" : ""}`}
                    popoverTarget="sidebar-more"
                >
                    <Ellipsis width={20} height={20} />
                    <span className="sidebar__label">More</span>
                </button>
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

            <div
                className="sidebar__bottom"
                id="sidebar-more"
                popover={mobile ? "auto" : undefined}
                onClick={(event) => {
                    if (mobile && event.target instanceof Element && event.target.closest("a"))
                        event.currentTarget.hidePopover();
                }}
            >
                {mobile && links.slice(4)}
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
                {basePath &&
                    (mobile ? (
                        <div className="sidebar__item">
                            Demo · {demoSession()?.writable === true ? "Session only" : "Read-only"}
                        </div>
                    ) : (
                        <Tooltip
                            label={
                                <>
                                    <strong>Demo mode</strong>
                                    <br />
                                    {sample}
                                    <br />
                                    {access}
                                </>
                            }
                            position="right"
                            offset={8}
                            ta="left"
                            withArrow
                            events={{ hover: true, focus: true, touch: true }}
                        >
                            <span
                                className="sidebar__demo"
                                tabIndex={0}
                                aria-label={`Demo mode. ${sample}. ${access}`}
                                role="img"
                            >
                                {collapsed ? "D" : "Demo"}
                            </span>
                        </Tooltip>
                    ))}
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
