import { dailyUpdate } from "@platform/updates.js";
import { t } from "./labels.js";
import { native } from "@platform/bridge.js";
import React, { useRef, useState, useEffect } from "react";
import { NavLink } from "react-router-dom";
import {
    ChartColumn,
    ListUl,
    LayoutHeaderCellsLarge,
    Wallet,
    Ellipsis,
    Tags,
    SlidersVertical,
    Gear,
    PersonGear,
    Plus,
    Xmark,
    Bell,
    ArrowRightFromSquare,
    Lock,
} from "@gravity-ui/icons";
import { PAGE_PATHS } from "@web/Sidebar.tsx";
import { useStore } from "@web/store.ts";
export { PAGE_PATHS };
const tabs = [
    ["dashboard", "Dashboard", ChartColumn],
    ["transactions", "Transactions", ListUl],
    ["budget", "Budget", LayoutHeaderCellsLarge],
    ["accounts", "Accounts", Wallet],
    ["rules", "Rules", SlidersVertical],
    ["categories", "Categories", Tags],
    ["settings", "Settings", Gear],
    ["admin", "Admin", PersonGear],
];
export function Sidebar({ basePath }) {
    const demo = basePath === "/demo";
    const [enable, setEnable] = useState(false);
    const [status, setStatus] = useState("");
    useEffect(() => {
        if (demo) return;
        dailyUpdate();
        native("biometrics")
            .then((r) => setEnable(r.available && !r.saved))
            .catch(() => {});
    }, [demo]);
    const canAdd = useStore((s) => s.snapshot?.accounts.some((a) => !a.archived));
    const user = useStore((s) => s.user);
    const menu = useRef(null);
    const close = () => menu.current.close();
    const notifications = () => document.querySelector(".inbox-tab");
    return (
        <nav className="mobile-nav" aria-label={t("Menu")}>
            <button
                className="glass notifications-toggle"
                aria-label={t("Notifications")}
                aria-haspopup="dialog"
                onClick={() => notifications()?.click()}
            >
                <Bell width={23} height={23} />
            </button>
            {canAdd && (
                <button
                    className="glass quick-add"
                    aria-label={t("Add transaction")}
                    onClick={() => window.dispatchEvent(new CustomEvent("quick"))}
                >
                    <Plus width={23} height={23} />
                    {t("Transaction")}
                </button>
            )}
            <button
                className="glass menu-toggle"
                aria-label={demo ? `${t("Menu")} · DEMO` : t("Menu")}
                aria-haspopup="dialog"
                onClick={() => menu.current.showModal()}
            >
                <Ellipsis width={26} height={26} />
                {demo && <span className="demo-label">DEMO</span>}
            </button>
            <dialog
                ref={menu}
                className="glass menu-sheet"
                aria-label={t("Menu")}
                onClick={(event) => {
                    if (
                        event.target === menu.current &&
                        event.clientX < menu.current.getBoundingClientRect().left
                    )
                        close();
                }}
            >
                <header>
                    <strong>Monori</strong>
                    <button onClick={close} aria-label={t("Close")}>
                        <Xmark width={22} height={22} />
                    </button>
                </header>
                <section>
                    {tabs.map(
                        ([id, label, Icon]) =>
                            (id !== "admin" || user?.isAdmin) &&
                            (!demo || id !== "rules") && (
                                <NavLink
                                    key={id}
                                    to={basePath + PAGE_PATHS[id]}
                                    onClick={() => {
                                        close();
                                        window.scrollTo({ top: 0, behavior: "instant" });
                                    }}
                                >
                                    <Icon width={22} height={22} />
                                    {t(label)}
                                </NavLink>
                            ),
                    )}
                    {enable && (
                        <button
                            onClick={() =>
                                native("enroll").then(
                                    () => {
                                        setEnable(false);
                                        setStatus("Biometric sign-in enabled");
                                    },
                                    (e) => setStatus(e.message),
                                )
                            }
                        >
                            <Lock />
                            {t("Enable biometric sign-in")}
                        </button>
                    )}
                    {status && <small role="status">{status}</small>}
                    {demo && <small>{t("Demo changes are not saved.")}</small>}
                    {demo ? (
                        <button onClick={() => location.replace("/")}>
                            <ArrowRightFromSquare />
                            {t("Exit demo")}
                        </button>
                    ) : (
                        <>
                            <small>{user?.email}</small>
                            <NavLink to="/logout" onClick={close}>
                                <ArrowRightFromSquare />
                                {t("Sign out")}
                            </NavLink>
                        </>
                    )}
                </section>
            </dialog>
        </nav>
    );
}
