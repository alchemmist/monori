import { t } from "./labels.js";
import React, { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { accountBalances } from "@web/engine/analytics.ts";
import { useStore, isDemo } from "@web/store.ts";
import Management from "@web/pages/AccountsPage.tsx";
import Badge from "@web/components/AccountBadge.tsx";
import { amount } from "./Activity.jsx";
export default function Accounts() {
    const snapshot = useStore((s) => s.snapshot);
    const open = useStore((s) => s.openTab);
    const progress = useStore((s) => s.txProgress);
    const [expanded, setExpanded] = useState(null);
    const [manage, setManage] = useState(false);
    const balances = useMemo(
        () => (!snapshot || progress ? null : accountBalances(snapshot)),
        [snapshot, progress],
    );
    if (!snapshot) return null;
    if (!balances || !snapshot.accounts.length) return <Management />;
    return (
        <section className="mobile-page">
            <header>
                <h1>{t("Accounts")}</h1>
                <button onClick={() => setManage(!manage)}>{t(manage ? "Done" : "Manage")}</button>
            </header>
            {manage ? (
                <Management />
            ) : (
                <>
                    {[false, true].map((archived) => (
                        <React.Fragment key={String(archived)}>
                            {snapshot.accounts
                                .filter((a) => !!a.archived === archived)
                                .map((a) => {
                                    const value = balances.get(a.id);
                                    return (
                                        <article className="account-detail" key={a.id}>
                                            <button
                                                aria-expanded={expanded === a.id}
                                                onClick={() =>
                                                    setExpanded(expanded === a.id ? null : a.id)
                                                }
                                            >
                                                <Badge account={a} size={36} />
                                                <span>
                                                    <strong>{a.name}</strong>
                                                    <small>
                                                        {a.archived ? "Archived · " : ""}
                                                        {a.type} · {a.currency}
                                                        {a.offBudget ? " · Off budget" : ""}
                                                    </small>
                                                </span>
                                                <b>
                                                    {value === undefined
                                                        ? "—"
                                                        : amount(value, a.currency)}
                                                </b>
                                            </button>
                                            {expanded === a.id && (
                                                <div className="filters">
                                                    <Link
                                                        to={
                                                            (isDemo() ? "/demo" : "") +
                                                            "/transactions?account=" +
                                                            a.id
                                                        }
                                                    >
                                                        {t("Transactions")}
                                                    </Link>
                                                    {!a.archived && (
                                                        <button
                                                            onClick={() =>
                                                                window.dispatchEvent(
                                                                    new CustomEvent("quick", {
                                                                        detail: a.id,
                                                                    }),
                                                                )
                                                            }
                                                        >
                                                            {t("Add")}
                                                        </button>
                                                    )}
                                                    <button
                                                        onClick={() =>
                                                            open(
                                                                "account-edit",
                                                                { accountId: a.id },
                                                                "account-edit:" + a.id,
                                                            )
                                                        }
                                                    >
                                                        {t("Edit")}
                                                    </button>
                                                    {!a.archived && (
                                                        <button
                                                            onClick={() =>
                                                                open(
                                                                    "account-reconcile",
                                                                    { accountId: a.id },
                                                                    "account-reconcile:" + a.id,
                                                                )
                                                            }
                                                        >
                                                            {t("Reconcile")}
                                                        </button>
                                                    )}
                                                </div>
                                            )}
                                        </article>
                                    );
                                })}
                        </React.Fragment>
                    ))}
                    <button
                        className="more-tools"
                        onClick={() => open("account-edit", {}, "account-new")}
                    >
                        {t("+ New account")}
                    </button>
                </>
            )}
        </section>
    );
}
