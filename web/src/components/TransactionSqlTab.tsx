import { useEffect, useRef, useState } from "react";
import { Button, Table, Group, Text, Textarea, Code, Stack } from "@mantine/core";
import { useStore } from "../store.js";
import { historyIncomplete } from "../engine/kernel.js";
import { localTables } from "../engine/localTable.js";
import { mergeTransactions } from "../mergeTransactions.js";
import Tab from "../ui/Tab.jsx";

interface Result {
    columns: string[];
    rows: string[][];
    truncated: boolean;
}
const samples = {
    "Totals by currency": `SELECT currency, printf('%.2f', SUM(amount) / 100.0) AS total
FROM transactions
GROUP BY currency ORDER BY currency`,
    Expenses: "SELECT id FROM transactions\nWHERE amount < 0 AND is_transfer = 0",
    "Top 10 expenses":
        "SELECT id FROM transactions\nWHERE amount < 0 AND is_transfer = 0\nORDER BY amount, id LIMIT 10",
    Uncategorized: "SELECT * FROM transactions\nWHERE category IS NULL AND is_split = 0",
    "Repeated payments": `WITH payments AS (
  SELECT id, count(*) OVER (
    PARTITION BY description, amount, currency
  ) AS repeats
  FROM transactions WHERE amount < 0
)
SELECT id FROM payments WHERE repeats >= 3`,
};
export default function TransactionSqlTab({ onClose }: { onClose: () => void }) {
    const filter = useStore((s) => s.sqlFilter);
    const [sql, setSql] = useState(filter?.sql ?? samples.Expenses);
    const [result, setResult] = useState<Result | null>(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const current = useRef<AbortController | null>(null);
    useEffect(() => () => current.current?.abort(), []);
    function stop() {
        current.current!.abort();
        current.current = null;
        setBusy(false);
    }
    function edit(value: string) {
        setSql(value);
        setError("");
        setResult(null);
    }
    async function run() {
        if (current.current || !sql.trim()) return;
        const controller = new AbortController();
        current.current = controller;
        const { signal } = controller;
        setBusy(true);
        setError("");
        setResult(null);
        function fail(message: string) {
            if (!signal.aborted) {
                setError(message);
                stop();
            }
        }
        try {
            const state = useStore.getState();
            if (!state.snapshot)
                return fail("Full history is not available yet. Try again after loading.");
            await localTables.get(state.snapshot)?.resume();
            signal.throwIfAborted();
            if (!useStore.getState().hiddenTx) await state.loadHiddenTx();
            signal.throwIfAborted();
            const { snapshot, hiddenTx, txProgress } = useStore.getState();
            function fullLedgerReady() {
                return (
                    snapshot != null &&
                    !txProgress &&
                    !historyIncomplete(snapshot) &&
                    !localTables.has(snapshot)
                );
            }

            if (!snapshot || !hiddenTx || !fullLedgerReady())
                return fail("Full history is not available yet. Try again after loading.");
            const worker = new Worker(new URL("../transactionSql.worker.ts", import.meta.url), {
                type: "module",
            });
            const timer = setTimeout(() => fail("Query timed out after 10 seconds."), 10000);
            signal.addEventListener("abort", () => {
                clearTimeout(timer);
                worker.terminate();
            });
            worker.onerror = () => fail("Unable to run SQLite. Try reloading the page.");
            worker.onmessage = ({
                data,
            }: MessageEvent<Result | { ids: Set<number> } | { error: string }>) => {
                if (current.current !== controller) return;
                if ("error" in data) return fail(data.error);
                const latest = useStore.getState();
                if (latest.snapshot !== snapshot || latest.hiddenTx !== hiddenTx)
                    return fail("Transactions changed. Run again.");
                if ("ids" in data) useStore.setState({ sqlFilter: { sql, ids: data.ids } });
                else setResult(data);
                stop();
            };
            worker.postMessage({
                sql,
                rows: mergeTransactions(snapshot.transactions, hiddenTx),
                accounts: new Map(
                    snapshot.accounts.map((a) => [a.id, { name: a.name, currency: a.currency }]),
                ),
                categories: new Map(snapshot.categories.map((c) => [c.id, c.name])),
            });
        } catch {
            fail("Could not load the complete ledger. Please retry.");
        }
    }
    return (
        <Tab
            title="Transaction SQL"
            strip="SQL"
            width={44}
            onClose={onClose}
            footer={
                <>
                    {filter && (
                        <Button
                            variant="subtle"
                            disabled={busy}
                            onClick={() => useStore.setState({ sqlFilter: null })}
                        >
                            Clear filter
                        </Button>
                    )}
                    {busy ? (
                        <Button variant="light" onClick={stop}>
                            Cancel
                        </Button>
                    ) : (
                        <Button disabled={!sql.trim()} onClick={() => void run()}>
                            Run SQL
                        </Button>
                    )}
                </>
            }
        >
            <Stack gap="sm">
                <Text size="sm">
                    Queries run locally on all transactions. Return <Code>id</Code> to filter the
                    ledger, or omit it to view results here.
                </Text>
                <Group gap={4}>
                    {Object.entries(samples).map(([label, value]) => (
                        <Button
                            key={label}
                            size="compact-xs"
                            variant="light"
                            disabled={busy}
                            onClick={() => edit(value)}
                        >
                            {label}
                        </Button>
                    ))}
                </Group>
                <Textarea
                    aria-label="SQL filter query"
                    autosize
                    minRows={7}
                    maxRows={16}
                    styles={{ input: { fontFamily: "monospace" } }}
                    spellCheck={false}
                    readOnly={busy}
                    maxLength={8192}
                    value={sql}
                    onChange={(e) => edit(e.currentTarget.value)}
                    onKeyDown={(e) => {
                        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                            e.preventDefault();
                            void run();
                        }
                    }}
                />
                <Group justify="space-between">
                    <Text size="xs" c="dimmed">
                        SQLite · Read-only
                    </Text>
                    <Text size="xs" c="dimmed">
                        Ctrl / ⌘ + Enter
                    </Text>
                </Group>
                {error && (
                    <Text role="alert" c="var(--m-expense)" size="sm">
                        {error}
                    </Text>
                )}
                {result && (
                    <Stack gap={4}>
                        <Text size="sm" fw={600}>
                            {result.truncated
                                ? "First 200 rows"
                                : `Results · ${result.rows.length}`}{" "}
                            · All transactions
                        </Text>
                        <div style={{ overflow: "auto", maxHeight: 240 }}>
                            <Table
                                aria-label="SQL results"
                                striped
                                stickyHeader
                                data={{ head: result.columns, body: result.rows }}
                            />
                        </div>
                    </Stack>
                )}
                <Text role="status" size="sm" fw={500}>
                    {busy
                        ? "Running…"
                        : filter
                          ? `Active filter · ${filter.ids.size} matches before other filters${filter.sql !== sql && !result ? " · Draft not applied" : ""}`
                          : "No SQL filter applied"}
                </Text>
                <Text size="sm" fw={600}>
                    transactions
                </Text>
                <Code block style={{ whiteSpace: "pre-wrap" }}>
                    id, date, amount, description, account, category, bank_category, comment,
                    currency, card, is_transfer, is_hidden, is_split
                </Code>
                <Text size="xs" c="dimmed">
                    Amounts are signed cents or kopecks. Flags are 0 or 1. Matches are fixed until
                    you run again. Sorting stays in the ledger.
                </Text>
            </Stack>
        </Tab>
    );
}
