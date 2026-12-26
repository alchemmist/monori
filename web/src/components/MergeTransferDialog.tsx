import { Stack } from "@mantine/core";
import { useState } from "react";
import { useStore } from "../store.js";
import { fmtDate, money } from "../format.js";
import AppDialog from "../ui/AppDialog.jsx";
import { FSelect } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import type { Transaction } from "../types.js";

export default function MergeTransferDialog({
    out,
    incoming,
    onClose,
    onMerged,
}: {
    out: Transaction;
    incoming: Transaction;
    onClose: () => void;
    onMerged: () => void;
}) {
    const { snapshot, linkTransfer, notify } = useStore();
    const [originalAccounts] = useState<[number, number]>([out.accountId, incoming.accountId]);
    const [from, setFrom] = useState(String(out.accountId));
    const [to, setTo] = useState(String(incoming.accountId));
    const [busy, setBusy] = useState(false);
    const [accounts] = useState(snapshot?.accounts ?? []);
    const options = (current: number) =>
        accounts
            .filter((a) => !a.archived || a.id === current)
            .map((a) => ({ value: String(a.id), label: a.name }));
    const fromOptions = options(out.accountId);
    const toOptions = options(incoming.accountId);
    const source = fromOptions.find((a) => a.value === from);
    const target = toOptions.find((a) => a.value === to);
    const valid = from !== to && source != null && target != null;
    const apply = async () => {
        setBusy(true);
        try {
            await linkTransfer(out.id, incoming.id, {
                originalAccounts,
                accountNames: [source!.label, target!.label],
                ...(Number(from) !== originalAccounts[0] && { fromAccountId: Number(from) }),
                ...(Number(to) !== originalAccounts[1] && { toAccountId: Number(to) }),
            });
            onMerged();
        } catch (error) {
            notify({ title: "Failed to merge transfer", theme: "danger", content: String(error) });
        } finally {
            setBusy(false);
        }
    };
    return (
        <AppDialog
            title="Merge as transfer"
            onClose={onClose}
            applyText="Merge"
            onApply={() => void apply()}
            applyLoading={busy}
            applyDisabled={!valid || busy}
        >
            <Stack gap="xs">
                <Txt>
                    {fmtDate(out.date)} · {out.description} · {money(out.amount, out.currency)}
                </Txt>
                <FSelect label="From account" value={from} onChange={setFrom} data={fromOptions} />
                <Txt>
                    {fmtDate(incoming.date)} · {incoming.description} ·{" "}
                    {money(incoming.amount, incoming.currency)}
                </Txt>
                <FSelect label="To account" value={to} onChange={setTo} data={toOptions} />
                {from === to && (
                    <Txt tone="danger">
                        Both transactions are on the same account. Choose the correct account for
                        one side.
                    </Txt>
                )}
                {out.amount !== -incoming.amount && (
                    <Txt tone="danger">
                        Amounts differ. Both amounts will be kept and excluded from the budget.
                    </Txt>
                )}
                <Txt caption>
                    Both transactions will be kept. Changing an account moves that transaction and
                    affects account balances.
                </Txt>
            </Stack>
        </AppDialog>
    );
}
