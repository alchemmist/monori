import { Link } from "react-router-dom";
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type CSSProperties } from "react";
import { Button, Checkbox } from "@mantine/core";
import { TrashBin } from "@gravity-ui/icons";
import { isDemo, useStore } from "../store.js";
import { api } from "../api.js";
import { DateField } from "./TransactionDateFilter.jsx";
import { useDateField } from "./useDateField.js";
import { reconciliationDelta } from "../engine/kernel.js";
import { exactAmountInput, parseExactRub } from "../format.js";
import { ACCOUNT_ICONS, ACCOUNT_COLORS, DEFAULT_ACCOUNT_COLOR } from "./accountIcons.js";
import { DEFAULT_CURRENCY, currencyOptions } from "../currencies.js";
import AccountBadge from "./AccountBadge.jsx";
import AppDialog from "../ui/AppDialog.jsx";
import Tab from "../ui/Tab.jsx";
import { FAmountInput, FSelect, FTextInput } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import type { Account, ReconcileEvent } from "../types.js";

const today = () => new Date().toISOString().slice(0, 10);

interface SwatchStyle extends CSSProperties {
    "--swatch": string;
}

const swatchStyle = (color: string): SwatchStyle => ({ "--swatch": color });

const ACCOUNT_TYPES = [
    { value: "card", label: "Card" },
    { value: "cash", label: "Cash" },
    { value: "savings", label: "Savings" },
    { value: "other", label: "Other" },
];

/** Downscale a picked image to a small square-ish PNG data URL so the snapshot
 * stays lean — the badge only ever renders it at ~30px. */
function fileToIconDataUrl(file: File, max = 128): Promise<string> {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
            URL.revokeObjectURL(url);
            const scale = Math.min(1, max / Math.max(img.width, img.height));
            const w = Math.max(1, Math.round(img.width * scale));
            const h = Math.max(1, Math.round(img.height * scale));
            const canvas = document.createElement("canvas");
            canvas.width = w;
            canvas.height = h;
            const context = canvas.getContext("2d");
            if (!context) {
                reject(new Error("Canvas is unavailable"));
                return;
            }
            context.drawImage(img, 0, 0, w, h);
            resolve(canvas.toDataURL("image/png"));
        };
        img.onerror = reject;
        img.src = url;
    });
}

export function AccountEditTab({
    account,
    onClose,
}: {
    account: Partial<Account>;
    onClose: () => void;
}) {
    const { snapshot, createAccount, patchAccount, notify } = useStore();
    if (!snapshot) throw new Error("Account editor requires a loaded snapshot");
    const isNew = account.id == null;

    // images already used by other accounts, so a logo can be reused without re-uploading
    const savedImages = useMemo(() => {
        const seen = new Set<string>();
        const out: string[] = [];
        for (const a of snapshot.accounts) {
            if (a.iconImage != null && a.iconImage !== "" && !seen.has(a.iconImage)) {
                seen.add(a.iconImage);
                out.push(a.iconImage);
            }
        }
        return out;
    }, [snapshot.accounts]);

    const [name, setName] = useState(account.name ?? "");
    const [type, setType] = useState(account.type ?? "other");
    const [offBudget, setOffBudget] = useState(account.offBudget ?? false);
    const hidden = useStore((s) => s.hiddenTx);
    const hasHistory =
        !isNew &&
        (snapshot.transactions.some((t) => t.accountId === account.id) ||
            hidden?.some((t) => t.accountId === account.id) === true);
    const [icon, setIcon] = useState(account.icon ?? "wallet");
    const [color, setColor] = useState(account.color ?? DEFAULT_ACCOUNT_COLOR);
    const [image, setImage] = useState(account.iconImage ?? "");
    const [currency, setCurrency] = useState(account.currency ?? DEFAULT_CURRENCY);
    const currencies = useMemo(() => currencyOptions(account.currency), [account.currency]);
    const [opening, setOpening] = useState(exactAmountInput(account.openingBalance ?? 0));
    const dateField = useDateField(account.openingDate?.slice(0, 10) ?? (isNew ? today() : ""));
    const openingDate = dateField.value;
    const [tails, setTails] = useState((account.cardTails ?? []).join(", "));
    const [busy, setBusy] = useState(false);
    const fileRef = useRef<HTMLInputElement>(null);

    const onPickImage = async (e: ChangeEvent<HTMLInputElement>) => {
        const file = e.target.files?.[0];
        e.target.value = "";
        if (!file) return;
        try {
            setImage(await fileToIconDataUrl(file));
        } catch {
            notify({ title: "Could not read that image", theme: "danger" });
        }
    };

    const apply = async () => {
        if (!name.trim() || dateField.invalid) return;
        const openingBalance = parseExactRub(opening);
        if (openingBalance == null) {
            notify({ title: "Opening balance is not a number", theme: "danger" });
            return;
        }
        setBusy(true);
        try {
            const body = {
                name: name.trim(),
                type,
                offBudget,
                icon,
                color,
                iconImage: image,
                currency: currency || DEFAULT_CURRENCY,
                openingBalance,
                ...(openingDate ? { openingDate } : {}),
                cardTails: tails
                    .split(",")
                    .map((t) => t.replace(/\D/g, ""))
                    .filter(Boolean),
            };
            if (account.id == null) await createAccount(body);
            else await patchAccount(account.id, body);
            onClose();
        } catch (e) {
            notify({
                title: isNew ? "Failed to create account" : "Failed to update account",
                theme: "danger",
                content: String(e),
            });
        } finally {
            setBusy(false);
        }
    };

    return (
        <Tab
            title={isNew ? "New account" : `Edit ${account.name}`}
            strip={isNew ? "New account" : (account.name ?? "Account")}
            onClose={onClose}
            footer={
                <Button
                    data-enter-submit
                    onClick={() => void apply()}
                    loading={busy}
                    disabled={!name.trim() || dateField.invalid}
                >
                    {isNew ? "Create" : "Save"}
                </Button>
            }
        >
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                <FTextInput
                    label="Name"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    autoFocus
                />
                <FSelect label="Type" value={type} onChange={setType} data={ACCOUNT_TYPES} />
                <Checkbox
                    label="Exclude from budget"
                    checked={offBudget}
                    disabled={hasHistory}
                    onChange={(event) => setOffBudget(event.currentTarget.checked)}
                    description={
                        hasHistory
                            ? "Budget participation cannot change after transactions exist."
                            : "Keep the balance visible without adding it to Available to budget."
                    }
                />
                <div>
                    <div className="appearance-head">
                        <Txt tone="secondary" caption>
                            Appearance
                        </Txt>
                        <AccountBadge account={{ icon, color, iconImage: image }} size={34} />
                    </div>

                    {image ? (
                        <div className="appearance-custom">
                            <Txt tone="secondary" caption>
                                Using a custom image. Icon and color don't apply.
                            </Txt>
                            <Button
                                variant="subtle"
                                size="s"
                                onClick={() => setImage("")}
                                title="Remove custom image"
                                leftSection={<TrashBin width={14} height={14} />}
                            >
                                Remove
                            </Button>
                        </div>
                    ) : (
                        <>
                            <div className="icon-picker">
                                {ACCOUNT_ICONS.map(({ name: iconName, Icon }) => (
                                    <button
                                        key={iconName}
                                        type="button"
                                        className={`icon-picker__item ${icon === iconName ? "icon-picker__item_active" : ""}`}
                                        onClick={() => setIcon(iconName)}
                                        aria-label={iconName}
                                        aria-pressed={icon === iconName}
                                    >
                                        <Icon width={18} height={18} />
                                    </button>
                                ))}
                            </div>
                            <div className="color-picker">
                                {ACCOUNT_COLORS.map((c) => (
                                    <button
                                        key={c}
                                        type="button"
                                        className={`color-picker__item ${color === c ? "color-picker__item_active" : ""}`}
                                        style={swatchStyle(c)}
                                        onClick={() => setColor(c)}
                                        aria-label={c}
                                        aria-pressed={color === c}
                                    />
                                ))}
                            </div>
                            <div className="image-reuse">
                                <Button
                                    variant="light"
                                    size="s"
                                    onClick={() => fileRef.current?.click()}
                                >
                                    Upload custom image…
                                </Button>
                                {savedImages.map((img) => (
                                    <button
                                        key={img}
                                        type="button"
                                        className="image-reuse__item"
                                        onClick={() => setImage(img)}
                                        title="Reuse this image"
                                    >
                                        <img src={img} alt="" />
                                    </button>
                                ))}
                            </div>
                        </>
                    )}
                    <input
                        ref={fileRef}
                        type="file"
                        accept="image/*"
                        hidden
                        onChange={(event) => void onPickImage(event)}
                    />
                </div>
                <FSelect
                    label="Currency"
                    value={currency}
                    onChange={setCurrency}
                    data={currencies}
                />
                <FAmountInput
                    label="Opening balance"
                    value={opening}
                    onChange={setOpening}
                    placeholder="0"
                />
                <DateField
                    label="Opening date"
                    field={dateField}
                    title="When the account was opened"
                />
                <FTextInput
                    label="Card tails"
                    value={tails}
                    onChange={(e) => setTails(e.target.value)}
                    placeholder="8181, 2947"
                    title="Last digits of the cards on this account — CSV import routes a statement here automatically"
                />
                <Txt tone="secondary" caption>
                    The running balance is the opening balance plus every transaction on this
                    account, in the account&apos;s own currency. New transactions here are recorded
                    in it; the ones already filed keep whatever they were spent in.
                </Txt>
            </div>
        </Tab>
    );
}

export function AccountDeleteDialog({
    account,
    accounts,
    onClose,
}: {
    account: Account;
    accounts: Account[];
    onClose: () => void;
}) {
    const { deleteAccount, notify, snapshot, hiddenTx } = useStore();
    const [txCount, setTxCount] = useState<number | "failed" | null>(null);
    useEffect(() => {
        setTxCount(null);
        if (isDemo()) {
            if (snapshot) {
                setTxCount(
                    [...snapshot.transactions, ...(hiddenTx ?? [])].filter(
                        (t) => t.accountId === account.id,
                    ).length,
                );
            }
            return;
        }
        let current = true;
        void api.accountTransactionCount(account.id).then(
            (total) => {
                if (current) setTxCount(total);
            },
            () => {
                if (current) setTxCount("failed");
            },
        );
        return () => {
            current = false;
        };
    }, [account.id, snapshot, hiddenTx]);
    const others = accounts.filter(
        (a) => a.id !== account.id && (a.offBudget ?? false) === (account.offBudget ?? false),
    );
    const [target, setTarget] = useState("");
    const [busy, setBusy] = useState(false);
    const canDelete = typeof txCount === "number" && (txCount === 0 || target !== "");

    const apply = async () => {
        if (!canDelete) return;
        setBusy(true);
        try {
            await deleteAccount(account.id, txCount === 0 ? undefined : +target);
            onClose();
        } catch (e) {
            notify({ title: "Failed to delete account", theme: "danger", content: String(e) });
        } finally {
            setBusy(false);
        }
    };

    return (
        <AppDialog
            title={`Delete ${account.name}`}
            onClose={onClose}
            applyText="Delete"
            onApply={() => void apply()}
            applyLoading={busy}
            applyDisabled={!canDelete}
            applyDanger
        >
            <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
                <Txt block>
                    {txCount === null
                        ? "Counting transactions…"
                        : txCount === "failed"
                          ? "Could not count transactions. Close this dialog and try again."
                          : txCount > 0
                            ? `${txCount} transactions belong to this account. Move them where?`
                            : "No transactions belong to this account."}
                </Txt>
                {typeof txCount === "number" && txCount > 0 && (
                    <FSelect
                        label="Move to"
                        value={target === "" ? null : target}
                        onChange={setTarget}
                        data={others.map((a) => ({ value: String(a.id), label: a.name }))}
                    />
                )}
            </div>
        </AppDialog>
    );
}

interface ReconcileTabProps {
    account: Account;
    balance: number;
    onClose: () => void;
}

export function AccountReconcileTab(props: ReconcileTabProps) {
    return <ReconcileForm key={props.account.id} {...props} />;
}

function ReconcileForm({ account, balance, onClose }: ReconcileTabProps) {
    const { reconcileAccount, reconcileHistory, notify, snapshot } = useStore();
    const demoReceipts = snapshot?.demoReconciles?.[account.id];
    const [history, setHistory] = useState<ReconcileEvent[] | "failed" | null>(null);
    const [historyVersion, refreshHistory] = useState<symbol>();
    useEffect(() => {
        let current = true;
        setHistory(null);
        void reconcileHistory(account.id).then(
            (rows) => {
                if (current) setHistory(rows);
            },
            () => {
                if (current) setHistory("failed");
            },
        );
        return () => {
            current = false;
        };
    }, [account.id, reconcileHistory, historyVersion, demoReceipts]);
    const [draft, setActual] = useState<string | null>(null);
    const actual = draft ?? exactAmountInput(balance);
    const [busy, setBusy] = useState(false);
    const actualKop = parseExactRub(actual);
    const delta = actualKop == null ? null : reconciliationDelta(account.id, balance, actualKop);

    const apply = async () => {
        if (actualKop == null) {
            notify({ title: "Balance is not a number", theme: "danger" });
            return;
        }
        setBusy(true);
        try {
            const res = await reconcileAccount(account.id, actualKop);
            notify({
                title:
                    res.delta === 0
                        ? "Already reconciled"
                        : `Adjustment of ${amount(res.delta)} posted`,
                theme: "success",
            });
            setActual(null);
            refreshHistory(Symbol());
        } catch (e) {
            notify({ title: "Failed to reconcile", theme: "danger", content: String(e) });
        } finally {
            setBusy(false);
        }
    };

    const amount = useMemo(() => {
        const options = { style: "currency", currency: account.currency } as const;
        const whole = new Intl.NumberFormat(undefined, { ...options, minimumFractionDigits: 0 });
        const fractional = new Intl.NumberFormat(undefined, {
            ...options,
            minimumFractionDigits: 2,
        });
        return (kop: number) => (kop % 100 === 0 ? whole : fractional).format(kop / 100);
    }, [account.currency]);
    const dateTime = useMemo(
        () => new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }),
        [],
    );
    const stamp = (iso: string) => dateTime.format(new Date(iso));
    return (
        <Tab
            title={`Reconcile ${account.name}`}
            strip={`Reconcile · ${account.name}`}
            persistKey="account-reconcile"
            width={30}
            onClose={onClose}
            footer={
                <Button
                    data-enter-submit
                    loading={busy}
                    disabled={delta == null}
                    onClick={() => void apply()}
                >
                    Reconcile
                </Button>
            }
        >
            <section className="rc-form">
                <div className="rc-balance">
                    <span>Computed balance</span>
                    <strong className="num">{amount(balance)}</strong>
                </div>
                <FAmountInput
                    label="Actual bank balance"
                    value={actual}
                    onChange={setActual}
                    autoFocus
                />
                {actualKop != null && delta == null && (
                    <p role="alert">Adjustment exceeds the supported amount range.</p>
                )}
                {delta != null && (
                    <p className="rc-note">
                        {delta === 0
                            ? "Balances match. No adjustment needed."
                            : `An adjustment of ${amount(delta)} will be posted.`}
                    </p>
                )}
            </section>
            <section className="rc-history" aria-label="Reconciliation history">
                <h3>History</h3>
                {history === null ? (
                    <p>Loading reconciliation history…</p>
                ) : history === "failed" ? (
                    <p>Could not load reconciliation history.</p>
                ) : !history.length ? (
                    <div className="rc-empty">
                        <strong>No reconciliations recorded.</strong>
                        <p>Your first balance check will appear here.</p>
                    </div>
                ) : (
                    <>
                        <p>Last reconciled: {stamp(history[0]!.createdAt)}</p>
                        <ol aria-label="Recent reconciliations">
                            {history.map((event) => (
                                <li key={event.id}>
                                    <header>
                                        <span className="rc-status" data-match={event.delta === 0}>
                                            {event.delta === 0 ? "Matched" : "Adjusted"}
                                        </span>
                                        <time dateTime={event.createdAt}>
                                            {stamp(event.createdAt)}
                                        </time>
                                    </header>
                                    <dl>
                                        {[
                                            ["Computed", amount(event.computedBalance)],
                                            ["Actual", amount(event.actualBalance)],
                                            [
                                                "Difference",
                                                (event.delta > 0 ? "+" : "") + amount(event.delta),
                                            ],
                                        ].map(([label, value]) => (
                                            <div key={label}>
                                                <dt>{label}</dt>
                                                <dd>{value}</dd>
                                            </div>
                                        ))}
                                    </dl>
                                    {event.adjustmentTxId != null && (
                                        <Link
                                            onClick={onClose}
                                            to={`${isDemo() ? "/demo" : ""}/transactions?transactionId=${event.adjustmentTxId}`}
                                        >
                                            Adjustment #{event.adjustmentTxId}{" "}
                                            <span aria-hidden="true">↗</span>
                                        </Link>
                                    )}
                                </li>
                            ))}
                        </ol>
                    </>
                )}
            </section>
        </Tab>
    );
}
