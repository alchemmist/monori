import { Stack } from "@mantine/core";
import { useState } from "react";
import { useStore } from "../store.js";
import { fmtDate, money } from "../format.js";
import AppDialog from "../ui/AppDialog.jsx";
import { FSelect } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import type { Account, Transaction } from "../types.js";

export default function ConvertTransferDialog({
    transaction,
    accounts,
    onClose,
}: {
    transaction: Transaction;
    accounts: Account[];
    onClose: () => void;
}) {
    const { convertToTransfer, notify } = useStore();
    const options = accounts.filter((a) => !a.archived && a.id !== transaction.accountId);
    const [accountId, setAccountId] = useState("");
    const [busy, setBusy] = useState(false);
    const valid = options.some((a) => String(a.id) === accountId);
    const incoming = transaction.amount > 0;
    const apply = async () => {
        if (!valid || busy) return;
        setBusy(true);
        try {
            await convertToTransfer(transaction.id, Number(accountId));
            notify({ title: "Transfer created", theme: "success" });
            onClose();
        } catch (error) {
            notify({ title: "Failed to create transfer", theme: "danger", content: String(error) });
        } finally {
            setBusy(false);
        }
    };
    return (
        <AppDialog
            title="Convert to transfer"
            onClose={onClose}
            applyText="Create transfer"
            onApply={() => void apply()}
            applyLoading={busy}
            applyDisabled={!valid || busy}
        >
            <Stack gap="xs">
                <Txt block>
                    {fmtDate(transaction.date)} · {transaction.description} ·{" "}
                    {money(transaction.amount)}
                </Txt>
                <Txt block>
                    {incoming ? "To" : "From"}:{" "}
                    {accounts.find((a) => a.id === transaction.accountId)?.name}
                </Txt>
                <FSelect
                    label={incoming ? "From account" : "To account"}
                    value={accountId === "" ? null : accountId}
                    onChange={setAccountId}
                    data={options.map((a) => ({ value: String(a.id), label: a.name }))}
                    placeholder="Choose an account"
                    searchable
                />
                <Txt tone="secondary" block>
                    {options.length === 0
                        ? "Add another active account to create a transfer."
                        : `A matching ${incoming ? "outflow" : "inflow"} will be created on the selected account. The existing transaction will be linked to it.`}
                </Txt>
            </Stack>
        </AppDialog>
    );
}
