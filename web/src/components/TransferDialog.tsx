import { useEffect, useState } from "react";
import { api } from "../api.js";
import { normalizeCurrency } from "../currencies.js";
import { convertAmount } from "../money.js";
import { useStore } from "../store.js";
import { DateField } from "./TransactionDateFilter.jsx";
import { useDateField } from "./useDateField.js";
import { parseRub } from "../format.js";
import AppDialog from "../ui/AppDialog.jsx";
import { FAmountInput, FSelect, FTextInput } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import type { Account, ExchangeRate } from "../types.js";

const today = () => new Date().toISOString().slice(0, 10);

export default function TransferDialog({
    accounts,
    onClose,
}: {
    accounts: Account[];
    onClose: () => void;
}) {
    const { createTransfer, notify, snapshot } = useStore();
    const active = accounts.filter((a) => !a.archived);
    const [from, setFrom] = useState(active[0] ? String(active[0].id) : "");
    const [to, setTo] = useState(active[1] ? String(active[1].id) : "");
    const [amount, setAmount] = useState("");
    const [toAmount, setToAmount] = useState("");
    const dateField = useDateField(today());
    const date = dateField.value;
    const [comment, setComment] = useState("");
    const [busy, setBusy] = useState(false);
    const [category, setCategory] = useState("");
    const source = active.find((a) => String(a.id) === from);
    const target = active.find((a) => String(a.id) === to);
    const fromCurrency = normalizeCurrency(source?.currency);
    const toCurrency = normalizeCurrency(target?.currency);
    const crossCurrency = fromCurrency !== toCurrency;
    const [quote, setQuote] = useState<{ day: string; rates: ExchangeRate[] } | null>(null);
    const conversionRates = quote?.day === date ? quote.rates : [];
    useEffect(() => {
        if (!date || !crossCurrency) {
            setQuote(null);
            return;
        }
        let current = true;
        void api.rates(date).then(
            ({ rates }) => {
                if (current) setQuote({ day: date, rates });
            },
            () => {
                if (current) setQuote({ day: date, rates: [] });
            },
        );
        return () => {
            current = false;
        };
    }, [date, crossCurrency, snapshot?.rates]);

    const fromTracking = source?.offBudget === true;
    const toTracking = target?.offBudget === true;
    const crossesBudget = fromTracking !== toTracking;
    if (!snapshot) throw new Error("Transfer requires a loaded snapshot");
    const groups = new Map(snapshot.groups.map((g) => [g.id, g.kind]));
    const categories = snapshot.categories.filter(
        (c) =>
            !c.archived &&
            (fromTracking
                ? groups.get(c.groupId) === "income"
                : ["expense", "goal"].includes(groups.get(c.groupId) ?? "")),
    );
    const categoryValid = categories.some((c) => String(c.id) === category);

    const amountKop = parseRub(amount);
    let converted: number | null = null;
    if (amountKop != null) {
        try {
            converted = convertAmount(amountKop, fromCurrency, toCurrency, conversionRates);
            // Stryker disable next-line BlockStatement: the body only restores the null the outer scope already set, so emptying it leaves the same suggestion
        } catch {
            converted = null;
        }
    }
    const toAmountKop = !crossCurrency
        ? amountKop
        : toAmount === ""
          ? converted
          : parseRub(toAmount);
    const valid =
        date !== "" &&
        source !== undefined &&
        target !== undefined &&
        from !== to &&
        // Stryker disable next-line ConditionalExpression: parseRub yields null only for unusable input, and the next `> 0` check already fails for null
        amountKop != null &&
        amountKop > 0 &&
        // Stryker disable next-line ConditionalExpression: parseRub yields null only for unusable input, and the next `> 0` check already fails for null
        toAmountKop != null &&
        toAmountKop > 0 &&
        (!crossesBudget || categoryValid);

    const apply = async () => {
        if (!valid) return;
        setBusy(true);
        try {
            await createTransfer({
                fromAccountId: +from,
                toAccountId: +to,
                amount: amountKop,
                ...(crossCurrency ? { toAmount: toAmountKop } : {}),
                date: `${date}T12:00:00`,
                comment: comment.trim(),
                ...(crossesBudget ? { categoryId: +category } : {}),
            });
            notify({ title: "Transfer created", theme: "success" });
            onClose();
        } catch (e) {
            notify({ title: "Failed to create transfer", theme: "danger", content: String(e) });
        } finally {
            setBusy(false);
        }
    };

    const options = active.map((a) => ({ value: String(a.id), label: a.name }));

    return (
        <AppDialog
            title="Transfer between accounts"
            onClose={onClose}
            applyText="Transfer"
            onApply={() => void apply()}
            applyLoading={busy}
            applyDisabled={!valid}
        >
            <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
                <FSelect
                    label="From"
                    value={from === "" ? null : from}
                    onChange={(value) => {
                        if (value !== from) setToAmount("");
                        setFrom(value);
                    }}
                    data={options}
                />
                <FSelect
                    label="To"
                    value={to === "" ? null : to}
                    onChange={(value) => {
                        if (value !== to) setToAmount("");
                        setTo(value);
                    }}
                    data={options}
                />
                {crossesBudget && (
                    <>
                        <FSelect
                            label={fromTracking ? "Income category" : "Budget category"}
                            value={categoryValid ? category : null}
                            onChange={setCategory}
                            data={categories.map((c) => ({ value: String(c.id), label: c.name }))}
                        />
                        <Txt tone="secondary" caption>
                            {fromTracking
                                ? "This transfer adds income to your available budget."
                                : "This transfer spends from the selected budget category."}
                        </Txt>
                    </>
                )}
                <FAmountInput
                    label={crossCurrency ? `Sent (${fromCurrency})` : "Amount"}
                    value={amount}
                    onChange={setAmount}
                    autoFocus
                />
                {crossCurrency && (
                    <>
                        <FAmountInput
                            label={`Received (${toCurrency})`}
                            value={toAmount}
                            placeholder={
                                converted == null ? "" : String(converted / 100).replace(".", ",")
                            }
                            onChange={setToAmount}
                        />
                        {converted == null && toAmount === "" && (
                            <Txt tone="danger" caption>
                                No exchange rate is available for this date. Enter the received
                                amount.
                            </Txt>
                        )}
                    </>
                )}
                <DateField label="Date" field={dateField} />
                <FTextInput
                    label="Comment"
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                />
                {from && to && from === to && (
                    <Txt tone="danger" caption>
                        Pick two different accounts.
                    </Txt>
                )}
            </div>
        </AppDialog>
    );
}
