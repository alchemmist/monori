import { Button, Group, Stack, Text } from "@mantine/core";
import { FSelect } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import { useEffect, useState } from "react";
import { api, readToken } from "../api.js";
import { fmtDate, rubExact } from "../format.js";
import { useStore } from "../store.js";
import type { Transaction } from "../types.js";
import AppDialog from "../ui/AppDialog.jsx";

const operationLabels = ["", "Purchase", "Refund", "Expense", "Expense return"];

type Entries = Awaited<ReturnType<typeof api.receiptChoices>>;
type Tx = Pick<Transaction, "id" | "description" | "amount" | "date" | "currency">;

function details({ receipt: r }: Entries[number]) {
    return `${fmtDate(r.issued)} ${r.issued.slice(11, 16)} · ${r.seller || r.place || r.inn} · ${rubExact(r.amount)} ₽`;
}

export default function ReceiptDialog({
    tx,
    accountCurrency = "RUB",
    onClose,
}: {
    tx: Tx;
    accountCurrency?: string;
    onClose: () => void;
}) {
    const currency = (tx.currency ?? "") || accountCurrency;
    const eligible = currency === "RUB" && accountCurrency === "RUB";
    const [refresh, setRefresh] = useState(0);
    const [readFailed, setReadFailed] = useState(false);
    const [session] = useState(readToken);
    const [entries, setEntries] = useState<Entries>([]);
    const [selected, select] = useState<string | null>(null);
    const [busy, setBusy] = useState(true);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    useEffect(() => {
        let active = true;
        void api.receiptChoices(tx.id).then(
            (rows) => {
                if (active) {
                    setEntries(rows);
                    setBusy(false);
                }
            },
            () => {
                if (active) {
                    setReadFailed(true);
                    setError("Could not load receipts. Retry to see current links.");
                    setBusy(false);
                }
            },
        );
        return () => {
            active = false;
        };
    }, [tx.id, refresh]);
    const linked = entries.find((e) => e.linked === tx.id);
    const choice = entries.find((e) => e.receipt.key === selected);
    const shown = (choice ?? linked)?.receipt;
    const available = eligible ? entries.filter((e) => e.linked == null) : [];
    function reload() {
        setEntries([]);
        setError("");
        setReadFailed(false);
        setBusy(true);
        setRefresh((n) => n + 1);
    }
    const suggested = available.filter(
        ({ receipt: r, manual }) =>
            !manual &&
            r.amount !== 0 &&
            r.amount === tx.amount &&
            Math.abs(Date.parse(r.issued.slice(0, 10)) - Date.parse(tx.date.slice(0, 10))) <=
                3 * 86400000,
    );
    const options = (rows: Entries) =>
        rows.map((row) => ({ value: row.receipt.key, label: details(row) }));

    async function decide(entry: Entries[number], link: boolean) {
        if (session !== readToken()) {
            setError("Account changed. Reload the page before updating receipts.");
            return;
        }
        setBusy(true);
        setError("");
        setNotice("");
        try {
            await api.decideReceipt(
                tx.id,
                linked?.receipt.key ?? null,
                entry.receipt.key,
                link,
                entry.transaction_uid,
            );
            if (session === readToken()) useStore.getState().bumpReceiptTick();
            setNotice(link ? "Receipt linked." : "Receipt excluded from automatic matching.");
            select(null);
            reload();
        } catch (reason) {
            setError(
                reason instanceof Error
                    ? reason.message
                    : "Could not update receipts. Please retry.",
            );
            setBusy(false);
        }
    }
    function renderActions() {
        return (
            <>
                {linked && !choice && (
                    <Button
                        variant="subtle"
                        disabled={busy}
                        onClick={() => void decide(linked, false)}
                    >
                        Unlink receipt
                    </Button>
                )}
                {choice && (
                    <Group justify="flex-end">
                        {!choice.manual && (
                            <Button
                                disabled={busy}
                                variant="subtle"
                                onClick={() => void decide(choice, false)}
                            >
                                Exclude from auto-match
                            </Button>
                        )}
                        <Button disabled={busy} onClick={() => void decide(choice, true)}>
                            {linked ? "Replace receipt" : "Link receipt"}
                        </Button>
                    </Group>
                )}
                {eligible && !busy && entries.length === 0 && !error && (
                    <Text>
                        No available receipts. Use FNS receipts in the Transactions dock to connect
                        and sync.
                    </Text>
                )}
            </>
        );
    }
    function renderMatches() {
        return (
            <>
                {busy ? (
                    <Text role="status">Loading receipts…</Text>
                ) : (
                    notice && <Text role="status">{notice}</Text>
                )}
                {linked && (
                    <Stack gap="xs">
                        <Text fw={500}>
                            {linked.manual ? "Linked manually" : "Linked automatically"}
                        </Text>
                        <Text>{details(linked)}</Text>
                    </Stack>
                )}
                {available.length > 0 && (
                    <FSelect
                        label={linked ? "Replace with" : "Find a receipt"}
                        placeholder="Search by seller, date or amount"
                        disabled={busy}
                        value={selected}
                        onChange={select}
                        data={[
                            { value: "", label: "Clear selection" },
                            {
                                group: "Same amount within 3 days",
                                options: options(suggested),
                            },
                            {
                                group: "Other receipts",
                                options: options(available.filter((e) => !suggested.includes(e))),
                            },
                        ]}
                    />
                )}
            </>
        );
    }
    return (
        <AppDialog title="FNS receipt" onClose={onClose}>
            <Stack gap="md">
                <Text fw={500}>
                    {tx.description} · {fmtDate(tx.date)} · {rubExact(tx.amount)} {currency}
                </Text>
                {!eligible && (
                    <Text size="sm">
                        Receipt linking requires a RUB transaction on a RUB account.
                    </Text>
                )}
                {readFailed && <Button onClick={reload}>Retry loading receipts</Button>}
                {error && (
                    <Txt role="alert" tone="danger" block>
                        {error}
                    </Txt>
                )}
                {renderMatches()}
                {shown && (
                    <Text size="sm" style={{ overflowWrap: "anywhere" }}>
                        {operationLabels[shown.operation]} · Total {rubExact(shown.total)} ₽
                        <br />
                        Cashless {rubExact(Math.abs(shown.amount))} ₽
                        <br />
                        {shown.place} · INN {shown.inn} · ID {shown.key}
                    </Text>
                )}
                {renderActions()}
            </Stack>
        </AppDialog>
    );
}
