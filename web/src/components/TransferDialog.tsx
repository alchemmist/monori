import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import { normalizeCurrency } from "../currencies.js";
import { convertAmount } from "../money.js";
import { useStore } from "../store.js";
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
    const { createTransfer, notify } = useStore();
    const active = accounts.filter((a) => !a.archived);
    const [from, setFrom] = useState(active[0] ? String(active[0].id) : "");
    const [to, setTo] = useState(active[1] ? String(active[1].id) : "");
    const [amount, setAmount] = useState("");
    const [toAmount, setToAmount] = useState("");
    const [date, setDate] = useState(today());
    const [comment, setComment] = useState("");
    const [busy, setBusy] = useState(false);
    const storedRates = useStore((state) => state.snapshot?.rates);
    const [quote, setQuote] = useState<{ day: string; rates: ExchangeRate[] } | null>(null);
    const conversionRates = quote?.day === date ? quote.rates : [];
    const byId = useMemo(
        () => new Map(active.map((account) => [String(account.id), account])),
        [active],
    );
    const fromCurrency = normalizeCurrency(byId.get(from)?.currency);
    const toCurrency = normalizeCurrency(byId.get(to)?.currency);

    useEffect(() => {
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
    }, [date, storedRates]);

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
    const toAmountKop =
        fromCurrency === toCurrency ? amountKop : toAmount === "" ? converted : parseRub(toAmount);
    const valid =
        byId.has(from) &&
        byId.has(to) &&
        from !== to &&
        // Stryker disable next-line ConditionalExpression: parseRub yields null only for unusable input, and the next `> 0` check already fails for null
        amountKop != null &&
        amountKop > 0 &&
        // Stryker disable next-line ConditionalExpression: parseRub yields null only for unusable input, and the next `> 0` check already fails for null
        toAmountKop != null &&
        toAmountKop > 0;

    const apply = async () => {
        if (!valid) return;
        setBusy(true);
        try {
            await createTransfer({
                fromAccountId: +from,
                toAccountId: +to,
                amount: amountKop,
                ...(fromCurrency === toCurrency ? {} : { toAmount: toAmountKop }),
                date: `${date}T12:00:00`,
                comment: comment.trim(),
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
                    onChange={setFrom}
                    data={options}
                />
                <FSelect label="To" value={to === "" ? null : to} onChange={setTo} data={options} />
                <FAmountInput
                    label={fromCurrency === toCurrency ? "Amount" : `Sent (${fromCurrency})`}
                    value={amount}
                    onChange={setAmount}
                    autoFocus
                />
                {fromCurrency !== toCurrency && (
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
                <FTextInput
                    label="Date"
                    type="date"
                    value={date}
                    onChange={(e) => setDate(e.target.value)}
                />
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
