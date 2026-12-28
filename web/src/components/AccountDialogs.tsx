export { AccountReconcileTab } from "./AccountReconcileTab.jsx";
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type CSSProperties } from "react";
import { Button, Checkbox } from "@mantine/core";
import { TrashBin } from "@gravity-ui/icons";
import { isDemo, useStore } from "../store.js";
import { api } from "../api.js";
import { DateField } from "./TransactionDateFilter.jsx";
import { useDateField } from "./useDateField.js";
import { exactAmountInput, parseExactRub } from "../format.js";
import { ACCOUNT_ICONS, ACCOUNT_COLORS, DEFAULT_ACCOUNT_COLOR } from "./accountIcons.js";
import { DEFAULT_CURRENCY } from "../currencies.js";
import AccountCurrencySelect from "./AccountCurrencySelect.jsx";
import AccountBadge from "./AccountBadge.jsx";
import AppDialog from "../ui/AppDialog.jsx";
import Tab from "../ui/Tab.jsx";
import { FAmountInput, FSelect, FTextInput } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import type { Account } from "../types.js";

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
    const [initialOffBudget] = useState(account.offBudget ?? false);
    const [offBudget, setOffBudget] = useState(initialOffBudget);
    const [icon, setIcon] = useState(account.icon ?? "wallet");
    const [color, setColor] = useState(account.color ?? DEFAULT_ACCOUNT_COLOR);
    const [image, setImage] = useState(account.iconImage ?? "");
    const [chosenCurrency, setCurrency] = useState<string>();
    const currency = chosenCurrency ?? account.currency ?? DEFAULT_CURRENCY;
    const picker = { initial: account.currency, value: currency, onChange: setCurrency };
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

    function accountPayload(openingBalance: number) {
        return {
            name: name.trim(),
            type,
            ...(isNew || offBudget !== initialOffBudget ? { offBudget } : {}),
            icon,
            color,
            iconImage: image,
            openingBalance,
            ...(openingDate ? { openingDate } : {}),
            cardTails: tails
                .split(",")
                .map((t) => t.replace(/\D/g, ""))
                .filter(Boolean),
        };
    }

    const apply = async () => {
        if (!name.trim() || dateField.invalid) return;
        const openingBalance = parseExactRub(opening);
        if (openingBalance == null) {
            notify({ title: "Opening balance is not a number", theme: "danger" });
            return;
        }
        setBusy(true);
        try {
            const body = accountPayload(openingBalance);
            if (account.id == null)
                await createAccount({ ...body, currency: currency || DEFAULT_CURRENCY });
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
                    onChange={(event) => setOffBudget(event.currentTarget.checked)}
                    description="Keep the balance visible without adding it to Available to budget. This setting applies to past and future transactions."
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
                {isNew ? (
                    <AccountCurrencySelect {...picker} />
                ) : (
                    <FTextInput label="Currency" value={account.currency} readOnly />
                )}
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
                    account. You can only choose the currency when creating the account.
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
