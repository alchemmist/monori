import { Check, ChevronDown } from "@gravity-ui/icons";
import { t } from "./labels.js";
import React, { useState, useMemo, useRef, useEffect } from "react";
import { useStore, isDemo } from "@web/store.ts";
import { useLocation, Link } from "react-router-dom";
import { Activity, amount } from "./Activity.jsx";
let remembered = "";
export default function Ledger() {
    const snapshot = useStore((s) => s.snapshot);
    const progress = useStore((s) => s.txProgress);
    const location = useLocation();
    const params = new URLSearchParams(location.search);
    if (progress || (snapshot.transactionsTotal ?? 0) > snapshot.transactions.length)
        return <p role="status">{t("Loading transactions…")}</p>;
    if (
        [...params.keys()].some((k) => !["account", "entry", "month"].includes(k)) ||
        params.getAll("account").length > 1
    )
        return (
            <Link className="more-tools" to={isDemo() ? "/demo/transactions" : "/transactions"}>
                {t("Unsupported filters — show all transactions")}
            </Link>
        );
    return <List key={location.search} snapshot={snapshot} params={params} />;
}
function List({ snapshot, params }) {
    const [query, setQuery] = useState(() => (params.size ? "" : remembered));
    const [account, setAccount] = useState(params.get("account") ?? "");
    const [month, setMonth] = useState(params.get("month") ?? "");
    const [limit, setLimit] = useState(60);
    const [entry, setEntry] = useState(Number(params.get("entry")));
    const dialog = useRef(null);
    const selected = snapshot.transactions.find((tx) => tx.id === entry);
    useEffect(() => {
        if (selected) dialog.current?.showModal();
    }, [selected]);
    const rows = useMemo(() => {
        const text = query.toLocaleLowerCase().trim(),
            rows = [];
        for (let i = snapshot.transactions.length - 1; i >= 0 && rows.length <= limit; i--) {
            const tx = snapshot.transactions[i];
            if (
                (account && tx.accountId !== Number(account)) ||
                (month && !tx.date.startsWith(month))
            )
                continue;
            if (!text || `${tx.description} ${tx.comment}`.toLocaleLowerCase().includes(text))
                rows.push(tx);
        }
        return rows;
    }, [snapshot, query, account, month, limit]);
    return (
        <section className="mobile-page">
            <header>
                <h1>{t("Transactions")}</h1>
            </header>
            <input
                type="search"
                aria-label={t("Search transactions")}
                placeholder={t("Search description or comment")}
                value={query}
                onChange={(e) => {
                    setQuery(e.target.value);
                    if (!params.size) remembered = e.target.value;
                }}
            />
            <div className="filters">
                <AccountFilter accounts={snapshot.accounts} value={account} onChange={setAccount} />
                {month && <button onClick={() => setMonth("")}>{month} ×</button>}
                {(query || account || month) && (
                    <button
                        onClick={() => {
                            remembered = "";
                            setQuery("");
                            setAccount("");
                            setMonth("");
                        }}
                    >
                        {t("Reset")}
                    </button>
                )}
            </div>
            <Activity rows={rows.slice(0, limit)} open={(tx) => setEntry(tx.id)} />
            {rows.length > limit && (
                <button className="more-tools" onClick={() => setLimit(limit + 60)}>
                    {t("Show more")}
                </button>
            )}
            {selected && (
                <dialog className="entry detail" ref={dialog} onClose={() => setEntry(null)}>
                    <header>
                        <strong>{selected.description || "Transaction"}</strong>
                        <button onClick={() => dialog.current.close()}>{t("Close")}</button>
                    </header>
                    <section>
                        <h2>
                            {amount(
                                selected.amount,
                                snapshot.accounts.find((a) => a.id === selected.accountId)
                                    ?.currency ?? "",
                                true,
                            )}
                        </h2>
                        <span>
                            {selected.date.slice(0, 10)} ·{" "}
                            {snapshot.accounts.find((a) => a.id === selected.accountId)?.name}
                        </span>
                        <span>
                            {selected.transferId
                                ? "Transfer"
                                : selected.refundOfId
                                  ? "Refund"
                                  : selected.splits?.length
                                    ? "Split"
                                    : (snapshot.categories.find((c) => c.id === selected.categoryId)
                                          ?.name ?? "Uncategorized")}
                        </span>
                        <p>{selected.comment}</p>
                        {selected.source === "manual" &&
                            !selected.transferId &&
                            !selected.refundOfId &&
                            !selected.splits?.length &&
                            !selected.refundIds?.length &&
                            snapshot.accounts.some(
                                (a) => a.id === selected.accountId && !a.archived,
                            ) &&
                            (!selected.categoryId ||
                                snapshot.categories.some(
                                    (c) => c.id === selected.categoryId && !c.archived,
                                )) && (
                                <button
                                    className="more-tools"
                                    onClick={() => {
                                        dialog.current.close();
                                        window.dispatchEvent(
                                            new CustomEvent("quick", {
                                                detail: { edit: selected },
                                            }),
                                        );
                                    }}
                                >
                                    {t("Edit transaction")}
                                </button>
                            )}
                    </section>
                </dialog>
            )}
        </section>
    );
}
function AccountFilter({ accounts, value, onChange }) {
    const menu = useRef(null);
    const options = [{ id: "", name: t("All accounts") }, ...accounts];
    const current = options.find((a) => String(a.id) === value);
    function open(event) {
        const rect = event.currentTarget.getBoundingClientRect();
        const node = menu.current;
        node.style.left = `${rect.left}px`;
        node.style.top = `${Math.min(rect.bottom + 6, window.innerHeight * 0.45)}px`;
        node.showModal();
        node.querySelector('[aria-pressed="true"]')?.focus();
    }
    return (
        <>
            <button
                data-scope
                className="account-filter"
                value={value}
                aria-haspopup="dialog"
                onClick={open}
            >
                <span>{current?.name ?? t("Account")}</span>
                <ChevronDown />
            </button>
            <dialog
                className="glass account-options"
                ref={menu}
                aria-label={t("Account")}
                onClick={(event) => {
                    if (event.target === menu.current) menu.current.close();
                }}
            >
                {options.map(({ id, name }) => {
                    const selected = String(id) === value;
                    return (
                        <button
                            key={id}
                            aria-pressed={selected}
                            onClick={() => {
                                onChange(String(id));
                                menu.current.close();
                            }}
                        >
                            {name}
                            {selected && <Check width={20} height={20} />}
                        </button>
                    );
                })}
            </dialog>
        </>
    );
}
