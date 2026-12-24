import { Button, Checkbox, FileButton, Group, Stack, Table, Text } from "@mantine/core";
import { FSelect } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import { useEffect, useRef, useState } from "react";
import { api, readToken } from "../api.js";
import { fmtDate, rubExact } from "../format.js";
import type { Transaction } from "../types.js";
import AppDialog from "../ui/AppDialog.jsx";

type Entries = Awaited<ReturnType<typeof api.receiptChoices>>;
type Report = Awaited<ReturnType<typeof api.importReceipts>>;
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
    const resetFile = useRef<() => void>(null);
    const [autoLink, setAutoLink] = useState(false);
    const [refresh, setRefresh] = useState(0);
    const [readFailed, setReadFailed] = useState(false);
    const [session] = useState(readToken);
    const [entries, setEntries] = useState<Entries>([]);
    const [selected, select] = useState<string | null>(null);
    const [preview, setPreview] = useState<{ file: File; report: Report } | null>(null);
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

    async function run(action: () => Promise<string>) {
        if (session !== readToken()) {
            setError("Account changed. Reload the page before importing receipts.");
            return;
        }
        setBusy(true);
        setError("");
        setNotice("");
        try {
            const message = await action();
            if (message) {
                setNotice(message);
                setPreview(null);
                select(null);
                reload();
            } else setBusy(false);
        } catch (reason) {
            setError(
                reason instanceof Error
                    ? reason.message
                    : "Could not update receipts. Please retry.",
            );
            setBusy(false);
        }
    }
    function decide(entry: Entries[number], link: boolean) {
        void run(async () => {
            await api.decideReceipt(
                tx.id,
                linked?.receipt.key ?? null,
                entry.receipt.key,
                link,
                entry.transaction_uid,
            );
            return link ? "Receipt linked." : "Receipt excluded from automatic matching.";
        });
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
                {busy ? (
                    <Text role="status">Loading receipts…</Text>
                ) : (
                    notice && <Text role="status">{notice}</Text>
                )}
                {preview ? (
                    <>
                        <Text fw={500}>Import preview for all accounts</Text>
                        <Text size="sm">
                            {preview.report.new} new receipts · {preview.report.matched} unique
                            matches · {preview.report.cash_only} cash-only ·{" "}
                            {preview.report.ambiguous} to review · {preview.report.unmatched}{" "}
                            without matches · {preview.report.skipped} skipped
                        </Text>
                        <Checkbox
                            checked={autoLink}
                            disabled={busy}
                            onChange={(event) => setAutoLink(event.currentTarget.checked)}
                            label="Automatically link unique same-day matches"
                            description="Leave unchecked to import receipts without linking. Wider date ranges always require manual review."
                        />
                        <Table
                            data={{
                                head: ["Date range", "With matches", "Conflicts"],
                                body: preview.report.windows.map((hits, i) => [
                                    i === 0 ? "Same day" : `±${i} ${i === 1 ? "day" : "days"}`,
                                    hits,
                                    preview.report.conflicts[i],
                                ]),
                            }}
                        />
                        <Group justify="flex-end">
                            <Button
                                disabled={busy}
                                variant="subtle"
                                onClick={() => setPreview(null)}
                            >
                                Cancel
                            </Button>
                            <Button
                                disabled={busy}
                                onClick={() =>
                                    void run(async () => {
                                        const saved = await api.importReceipts(
                                            preview.file,
                                            true,
                                            autoLink,
                                        );
                                        return `Imported: ${saved.new}. Linked: ${autoLink ? saved.matched : 0}.`;
                                    })
                                }
                            >
                                Import receipts
                            </Button>
                        </Group>
                    </>
                ) : (
                    <>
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
                                        options: options(
                                            available.filter((e) => !suggested.includes(e)),
                                        ),
                                    },
                                ]}
                            />
                        )}
                        {shown && (
                            <Text size="sm" style={{ overflowWrap: "anywhere" }}>
                                {shown.operation === 1 ? "Purchase" : "Refund"} · Total{" "}
                                {rubExact(shown.total)} ₽
                                <br />
                                Cashless {rubExact(Math.abs(shown.amount))} ₽
                                <br />
                                {shown.place} · INN {shown.inn} · ID {shown.key}
                            </Text>
                        )}
                        {linked && !choice && (
                            <Button
                                variant="subtle"
                                disabled={busy}
                                onClick={() => decide(linked, false)}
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
                                        onClick={() => decide(choice, false)}
                                    >
                                        Exclude from auto-match
                                    </Button>
                                )}
                                <Button disabled={busy} onClick={() => decide(choice, true)}>
                                    {linked ? "Replace receipt" : "Link receipt"}
                                </Button>
                            </Group>
                        )}
                        {eligible && !busy && entries.length === 0 && !error && (
                            <Text>
                                No available receipts. Choose receipts.csv from lkdr_parser to
                                preview matches.
                            </Text>
                        )}
                        <FileButton
                            accept=".csv"
                            resetRef={resetFile}
                            onChange={(file) => {
                                resetFile.current?.();
                                setAutoLink(false);
                                if (file)
                                    void run(async () => {
                                        setPreview({
                                            file,
                                            report: await api.importReceipts(file, false),
                                        });
                                        return "";
                                    });
                            }}
                        >
                            {(props) => (
                                <Button {...props} variant="outline" disabled={busy || readFailed}>
                                    Preview receipts CSV
                                </Button>
                            )}
                        </FileButton>
                    </>
                )}
            </Stack>
        </AppDialog>
    );
}
