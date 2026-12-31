import { t } from "./labels.js";
import React, { useRef, useState, useEffect } from "react";
import { useStore, isDemo } from "@web/store.ts";
import { api } from "@web/api.ts";
import { parseExactRub, exactAmountInput } from "@web/format.ts";
import { ensureKernelReady } from "@web/engine/kernel.ts";

function today() {
    const d = new Date();
    return [
        d.getFullYear(),
        String(d.getMonth() + 1).padStart(2, "0"),
        String(d.getDate()).padStart(2, "0"),
    ].join("-");
}
export default function Quick() {
    const snapshot = useStore((s) => s.snapshot);
    const [open, setOpen] = useState(false);
    const [editing, setEditing] = useState(null);
    const [account, setAccount] = useState(null);
    const [saved, setSaved] = useState(false);
    useEffect(() => {
        const show = (e) => {
            const tx = e.detail?.edit;
            setEditing(tx);
            setAccount(
                tx?.accountId ??
                    e.detail ??
                    document.querySelector(".mobile-page button[data-scope]")?.value,
            );
            setOpen(true);
        };
        window.addEventListener("quick", show);
        return () => window.removeEventListener("quick", show);
    }, []);
    useEffect(() => {
        if (saved) {
            const timer = setTimeout(() => setSaved(false), 2500);
            return () => clearTimeout(timer);
        }
    }, [saved]);
    if (!snapshot) return null;
    const accounts = snapshot.accounts.filter((a) => !a.archived);
    if (!accounts.length) return null;
    return (
        <>
            {open && (
                <Entry
                    editing={editing}
                    account={account}
                    accounts={accounts}
                    categories={snapshot.categories.filter((c) => !c.archived)}
                    close={(success) => {
                        setOpen(false);
                        setSaved(success);
                    }}
                />
            )}
            {saved && (
                <div className="quick-saved" role="status">
                    {t("Transaction saved")}
                </div>
            )}
        </>
    );
}
function Entry({ editing, account, accounts, categories, close }) {
    const dialog = useRef(null);
    const writing = useRef(false);
    const dirty = useRef(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [discard, setDiscard] = useState(false);
    const [unknown, setUnknown] = useState(false);
    const [mode, setMode] = useState(editing?.amount > 0 ? "Income" : "Expense");
    const [source, setSource] = useState(
        accounts.find((a) => a.id === Number(account)) ?? accounts[0],
    );
    const transfer = mode === "Transfer";
    const targets = accounts.filter((a) => a.id !== source.id && a.currency === source.currency);
    const [category, setCategory] = useState(editing?.categoryId ? String(editing.categoryId) : "");
    useEffect(() => {
        const el = dialog.current;
        const top = window.scrollY;
        el.showModal();
        el.querySelector("input").focus({ preventScroll: true });
        return () => {
            el.close();
            window.scrollTo({ top, behavior: "instant" });
        };
    }, []);
    function cancel(event) {
        event.preventDefault();
        if (writing.current) return;
        if (discard) setDiscard(false);
        else if (dirty.current) setDiscard(true);
        else close(false);
    }
    async function save(e) {
        e.preventDefault();
        if (writing.current || unknown) return;
        const form = e.currentTarget,
            data = new FormData(form);
        writing.current = true;
        setBusy(true);
        setError("");
        let sent = false;
        try {
            await ensureKernelReady();
            const text = data.get("amount").trim();
            const amount = /^(?:\d+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?:[.,]\d{1,2})?$/.test(text)
                ? parseExactRub(text)
                : null;
            if (!amount || amount < 0) {
                form.elements.amount.focus();
                setError(t("Enter a positive amount with up to two decimals."));
                return;
            }
            if (transfer && !targets.length) {
                setError(t("Select two accounts in the same currency."));
                return;
            }
            const state = useStore.getState();
            if (!state.snapshot.accounts.some((a) => a.id === source.id && !a.archived)) {
                setError("Select an active account.");
                return;
            }
            const body = {
                accountId: Number(data.get("account")),
                amount: mode === "Income" ? amount : -amount,
                categoryId: category ? Number(category) : null,
                date: data.get("date"),
                description: data.get("description").trim(),
                comment: data.get("comment"),
            };
            if (editing) {
                const latest = state.snapshot.transactions.find((t) => t.id === editing.id);
                if (JSON.stringify(latest) !== JSON.stringify(editing)) {
                    setError("This transaction changed. Reopen it before editing.");
                    return;
                }
                if (body.date === editing.date.slice(0, 10)) delete body.date;
                if (isDemo()) {
                    await state.updateTransaction(editing.id, body);
                    close(true);
                    return;
                }
                if (!body.categoryId) body.categoryId = 0;
                sent = true;
                await api.patchTx(editing.id, body);
                close(true);
                await state.load({ preserveView: true });
                return;
            }
            sent = true;
            if (transfer)
                await useStore.getState().createTransfer({
                    fromAccountId: source.id,
                    toAccountId: Number(data.get("to")),
                    date: data.get("date") + "T12:00:00",
                    amount,
                    comment: data.get("comment"),
                });
            else await state.addTransaction(body);
            close(true);
        } catch (e) {
            if (sent && !(e.cause >= 400 && e.cause < 500)) {
                setUnknown(true);
                setError(t("Save not confirmed. Check Transactions before entering it again."));
            } else setError(t("Could not save. Check the amount, account and date."));
        } finally {
            writing.current = false;
            setBusy(false);
        }
    }
    return (
        <dialog ref={dialog} className="entry" onCancel={cancel} aria-label={t("Add transaction")}>
            {discard && (
                <div className="discard">
                    <strong>{t("Discard changes?")}</strong>
                    <button onClick={() => setDiscard(false)}>{t("Cancel")}</button>
                    <button onClick={() => close(false)}>{t("Discard")}</button>
                </div>
            )}
            <form hidden={discard} onSubmit={save} onChange={() => (dirty.current = true)}>
                <header>
                    <button type="button" onClick={cancel}>
                        {t("Cancel")}
                    </button>
                    <strong>{t(editing ? "Edit transaction" : "New transaction")}</strong>
                    <button disabled={busy || unknown}>{t("Save")}</button>
                </header>
                {error && <div role="alert">{t(error)}</div>}
                <section>
                    <input
                        name="amount"
                        defaultValue={editing ? exactAmountInput(Math.abs(editing.amount)) : ""}
                        inputMode="decimal"
                        placeholder="0.00"
                        aria-label={t("Amount")}
                        required
                        autoComplete="off"
                    />
                    <div className="modes">
                        {[
                            "Expense",
                            "Income",
                            ...(!editing && accounts.length > 1 ? ["Transfer"] : []),
                        ].map((name) => (
                            <button
                                type="button"
                                key={name}
                                aria-pressed={mode === name}
                                onClick={() => {
                                    setMode(name);
                                    dirty.current = true;
                                }}
                            >
                                {t(name)}
                            </button>
                        ))}
                    </div>
                    <label>
                        {t("Account")}
                        <select
                            name="account"
                            value={source.id}
                            onChange={(e) =>
                                setSource(accounts.find((a) => a.id === Number(e.target.value)))
                            }
                        >
                            {accounts.map((a) => (
                                <option key={a.id} value={a.id}>
                                    {a.name} · {a.currency}
                                </option>
                            ))}
                        </select>
                    </label>
                    {transfer ? (
                        <label>
                            {t("To")}
                            <select required name="to">
                                {targets.map((a) => (
                                    <option key={a.id} value={a.id}>
                                        {a.name} · {a.currency}
                                    </option>
                                ))}
                            </select>
                        </label>
                    ) : (
                        <label>
                            {t("Category")}
                            <select value={category} onChange={(e) => setCategory(e.target.value)}>
                                <option value="">{t("Uncategorized")}</option>
                                {categories.map((c) => (
                                    <option key={c.id} value={c.id}>
                                        {c.name}
                                    </option>
                                ))}
                            </select>
                        </label>
                    )}
                    {!transfer && !category && (
                        <small>{t("Uncategorized entries are excluded from balances.")}</small>
                    )}
                    <label>
                        {t("Date")}
                        <input
                            type="date"
                            name="date"
                            defaultValue={editing?.date.slice(0, 10) ?? today()}
                            required
                        />
                    </label>
                    <input
                        hidden={transfer}
                        placeholder={t("Description")}
                        aria-label={t("Description")}
                        name="description"
                        defaultValue={editing?.description}
                    />
                    <input
                        placeholder={t("Comment")}
                        aria-label={t("Comment")}
                        name="comment"
                        defaultValue={editing?.comment}
                    />
                </section>
            </form>
        </dialog>
    );
}
