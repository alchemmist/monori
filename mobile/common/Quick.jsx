import { t } from "./labels.js";
import React, { useRef, useState, useEffect } from "react";
import { useStore, isDemo } from "@web/store.ts";
import { categoryFits, prepareEntry, writeEntry } from "./quickEntry.js";
import { exactAmountInput } from "@web/format.ts";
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
    const [draft, setDraft] = useState(null);
    const [saved, setSaved] = useState(false);
    useEffect(() => {
        const show = (e) => {
            if (!useStore.getState().snapshot?.accounts.some((a) => !a.archived)) return;
            const editing = e.detail?.edit;
            const account =
                editing?.accountId ??
                e.detail ??
                document.querySelector(".mobile-page button[data-scope]")?.value;
            // A second launch must not retarget an open form or reset its write lock.
            setDraft((current) => current ?? { editing, account });
            setSaved(false);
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
    return (
        <>
            {draft && (
                <Entry
                    {...draft}
                    groups={snapshot.groups}
                    accounts={accounts}
                    categories={snapshot.categories.filter((c) => !c.archived)}
                    close={(success) => {
                        setDraft(null);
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
function Entry({ editing, account, accounts, categories, groups, close }) {
    const dialog = useRef(null);
    const locked = useRef(false);
    const dirty = useRef(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [discard, setDiscard] = useState(false);
    const [finished, setFinished] = useState(false);
    const [mode, setMode] = useState(editing?.amount > 0 ? "Income" : "Expense");
    const [source, setSource] = useState(() =>
        account == null || account === ""
            ? accounts[0]
            : accounts.find((a) => String(a.id) === String(account)),
    );
    const transfer = mode === "Transfer";
    const targets = accounts.filter((a) => a.id !== source?.id && a.currency === source?.currency);
    const [target, setTarget] = useState("");
    const choices = categories.filter((c) => categoryFits(groups, c, mode));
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
        if (finished) return close(false);
        if (locked.current) return;
        if (discard) setDiscard(false);
        else if (dirty.current) setDiscard(true);
        else close(false);
    }
    async function save(e) {
        e.preventDefault();
        if (locked.current || discard) return;
        locked.current = true;
        setBusy(true);
        setError("");
        const form = e.currentTarget;
        function reject(message = "Could not save. Check the amount, account and date.", field) {
            locked.current = false;
            setBusy(false);
            setError(message);
            if (field) form.elements.namedItem(field)?.focus();
        }
        let entry, state;
        try {
            const data = new FormData(form);
            await ensureKernelReady();
            state = useStore.getState();
            entry = prepareEntry(state.snapshot, data, { mode, source, target, category, editing });
        } catch {
            return reject();
        }
        if (entry.error) return reject(entry.error, entry.field);
        const outcome = await writeEntry(state, entry.body, { editing, transfer, demo: isDemo() });
        if (outcome === "rejected") return reject();
        if (outcome === "saved") return close(true);
        setBusy(false);
        setFinished(true);
        setError(
            outcome === "stale"
                ? "Transaction saved. Refresh Transactions before editing again."
                : "Save not confirmed. Check Transactions before entering it again.",
        );
    }
    const frozen = busy || finished;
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
                    <button type="button" disabled={busy} onClick={cancel}>
                        {t(finished ? "Close" : "Cancel")}
                    </button>
                    <strong>{t(editing ? "Edit transaction" : "New transaction")}</strong>
                    <button disabled={frozen}>{t("Save")}</button>
                </header>
                {error && <div role="alert">{t(error)}</div>}
                <section>
                    <input
                        readOnly={frozen}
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
                                disabled={frozen}
                                aria-pressed={mode === name}
                                onClick={() => {
                                    if (name !== mode) setCategory("");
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
                            disabled={frozen}
                            name="account"
                            value={source?.id ?? ""}
                            onChange={(e) => {
                                setSource(accounts.find((a) => String(a.id) === e.target.value));
                                setTarget("");
                            }}
                        >
                            {!accounts.some((a) => a.id === source?.id) && (
                                <option value="">—</option>
                            )}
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
                            <select
                                disabled={frozen}
                                name="to"
                                value={target}
                                onChange={(e) => setTarget(e.target.value)}
                            >
                                <option value="">—</option>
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
                            <select
                                disabled={frozen}
                                name="category"
                                value={category}
                                onChange={(e) => setCategory(e.target.value)}
                            >
                                {category && !choices.some((c) => String(c.id) === category) && (
                                    <option value={category} disabled>
                                        —
                                    </option>
                                )}
                                <option value="">{t("Uncategorized")}</option>
                                {choices.map((c) => (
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
                            readOnly={frozen}
                            name="date"
                            defaultValue={editing?.date.slice(0, 10) ?? today()}
                            required
                        />
                    </label>
                    <input
                        hidden={transfer}
                        placeholder={t("Description")}
                        aria-label={t("Description")}
                        readOnly={frozen}
                        name="description"
                        defaultValue={editing?.description}
                    />
                    <input
                        placeholder={t("Comment")}
                        aria-label={t("Comment")}
                        readOnly={frozen}
                        name="comment"
                        defaultValue={editing?.comment}
                    />
                </section>
            </form>
        </dialog>
    );
}
