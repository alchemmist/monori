import { Stack } from "@mantine/core";
import { useEffect, useRef, useState } from "react";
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
    const { convertToTransfer, load, notify, snapshot } = useStore();
    const close = useRef<(() => void) | null>(null);
    useEffect(() => {
        close.current = onClose;
        return () => {
            close.current = null;
        };
    }, [onClose]);
    const options = accounts.filter((a) => !a.archived && a.id !== transaction.accountId);
    const [accountId, setAccountId] = useState("");
    const [category, setCategory] = useState("");
    const [busy, setBusy] = useState(false);
    const [created, setCreated] = useState(false);
    const [refreshError, setRefreshError] = useState<string | null>(null);
    const selectedAccount = options.find((a) => String(a.id) === accountId);
    const needsCategory =
        accounts.find((a) => a.id === transaction.accountId)?.offBudget === true &&
        selectedAccount !== undefined &&
        selectedAccount.offBudget !== true;
    const incoming = Math.sign(transaction.amount) === 1;
    const groups = new Map(snapshot?.groups.map((g) => [g.id, g.kind]));
    const categories = (snapshot?.categories ?? []).filter(
        (c) =>
            !c.archived &&
            (incoming
                ? ["expense", "goal"].includes(groups.get(c.groupId) ?? "")
                : groups.get(c.groupId) === "income"),
    );
    const categoryValid = categories.some((c) => String(c.id) === category);
    const valid = selectedAccount !== undefined && (!needsCategory || categoryValid);
    const apply = async () => {
        if (!valid) return;
        setBusy(true);
        try {
            const result = await convertToTransfer(
                transaction.id,
                Number(accountId),
                needsCategory ? Number(category) : undefined,
            );
            if (!close.current) return;
            setCreated(true);
            setRefreshError(result.refreshError);
            if (result.refreshError !== null) {
                notify({
                    title: "Transfer created, but refresh failed",
                    theme: "warning",
                    content: result.refreshError,
                });
                return;
            }
            notify({ title: "Transfer created", theme: "success" });
            close.current();
        } catch (error) {
            if (close.current)
                notify({
                    title: "Failed to create transfer",
                    theme: "danger",
                    content: String(error),
                });
        } finally {
            setBusy(false);
        }
    };
    const retryRefresh = async () => {
        setBusy(true);
        const error = await load({ preserveView: true });
        if (!close.current) return;
        setRefreshError(error);
        setBusy(false);
        if (error === null) {
            notify({ title: "Transactions refreshed", theme: "success" });
            close.current();
        }
    };
    return (
        <AppDialog
            title={created ? "Transfer created" : "Convert to transfer"}
            onClose={onClose}
            cancelText={created ? "Close" : "Cancel"}
            applyText={created ? "Retry refresh" : "Create transfer"}
            onApply={() => void (created ? retryRefresh() : apply())}
            applyLoading={busy}
            applyDisabled={(!created && !valid) || busy}
        >
            <Stack gap="xs">
                <Txt block>
                    {fmtDate(transaction.date)} · {transaction.description} ·{" "}
                    {money(transaction.amount, transaction.currency)}
                </Txt>
                {refreshError !== null && (
                    <Txt role="alert" tone="danger" block>
                        Transfer created, but the transaction list could not be refreshed.{" "}
                        {refreshError}
                    </Txt>
                )}
                {!created && (
                    <>
                        <Txt block>
                            {incoming ? "To" : "From"}:{" "}
                            {accounts.find((a) => a.id === transaction.accountId)?.name}
                        </Txt>
                        <FSelect
                            label={incoming ? "From account" : "To account"}
                            value={accountId}
                            onChange={setAccountId}
                            data={options.map((a) => ({ value: String(a.id), label: a.name }))}
                            placeholder="Choose an account"
                            searchable
                        />
                        {needsCategory && (
                            <>
                                <FSelect
                                    label={incoming ? "Budget category" : "Income category"}
                                    value={categoryValid ? category : null}
                                    onChange={setCategory}
                                    data={categories.map((c) => ({
                                        value: String(c.id),
                                        label: c.name,
                                    }))}
                                />
                                <Txt tone="secondary" caption>
                                    {incoming
                                        ? "This transfer spends from the selected budget category."
                                        : "This transfer adds income to your available budget."}
                                </Txt>
                            </>
                        )}
                        <Txt tone="secondary" block>
                            {options.length === 0
                                ? "Add another active account to create a transfer."
                                : `A matching ${incoming ? "outflow" : "inflow"} will be created on the selected account. The existing transaction will be linked to it.`}
                        </Txt>
                    </>
                )}
            </Stack>
        </AppDialog>
    );
}
