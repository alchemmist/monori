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
    const [from, setFrom] = useState(String(out.accountId));
    const [to, setTo] = useState(String(incoming.accountId));
    const [busy, setBusy] = useState(false);
    const options = (snapshot?.accounts ?? [])
        .filter((a) => !a.archived)
        .map((a) => ({ value: String(a.id), label: a.name }));
    const valid = from !== to && [from, to].every((id) => options.some((a) => a.value === id));
    const apply = async () => {
        setBusy(true);
        try {
            await linkTransfer(out.id, incoming.id, {
                ...(Number(from) !== out.accountId && { fromAccountId: Number(from) }),
                ...(Number(to) !== incoming.accountId && { toAccountId: Number(to) }),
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
                    {fmtDate(out.date)} · {out.description} · {money(out.amount)}
                </Txt>
                <FSelect label="From account" value={from} onChange={setFrom} data={options} />
                <Txt>
                    {fmtDate(incoming.date)} · {incoming.description} · {money(incoming.amount)}
                </Txt>
                <FSelect label="To account" value={to} onChange={setTo} data={options} />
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
