import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { Button, Checkbox, Text } from "@mantine/core";
import { Pencil, Plus, TrashBin } from "@gravity-ui/icons";
import { api } from "../api.js";
import { recurringScheduleSchema } from "../apiSchemas.js";
import { DateField } from "../components/TransactionDateFilter.jsx";
import { useDateField } from "../components/useDateField.js";
import type { RecurringBody, RecurringSchedule, Snapshot } from "../types.js";
import { amountInput, money, parseRub } from "../format.js";
import { isDemo, useStore } from "../store.js";
import AppDialog from "../ui/AppDialog.jsx";
import { FAmountInput, FSelect, FTextInput } from "../ui/fields.jsx";
import { showRecurringReminders } from "../ui/notify.js";
import Tag from "../ui/Tag.jsx";
import "./recurring.css";

const today = () => {
    const now = new Date();
    now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
    return now.toISOString().slice(0, 10);
};
const frequencySchema = recurringScheduleSchema.shape.frequency;
const FREQUENCIES = frequencySchema.options.map((value) => ({
    value,
    label: value.charAt(0).toUpperCase() + value.slice(1),
}));

export default function RecurringPage() {
    const snapshot = useStore((s) => s.snapshot);
    const load = useStore((s) => s.load);
    const notify = useStore((s) => s.notify);
    const demo = isDemo();
    const [rows, setRows] = useState<RecurringSchedule[]>([]);
    const [loading, setLoading] = useState(!demo);
    const [dialog, setDialog] = useState<RecurringSchedule | "new" | null>(null);

    const refresh = useCallback(async () => {
        if (demo) return;
        try {
            const result = await api.recurring();
            setRows(result.rows);
            if (result.createdTransactionIds.length) {
                await load();
                notify({
                    title: `${result.createdTransactionIds.length} recurring transaction${result.createdTransactionIds.length === 1 ? "" : "s"} created`,
                    theme: "success",
                });
            }
            showRecurringReminders(result.dueReminderIds.length);
        } catch (error) {
            notify({ title: "Failed to load schedules", content: String(error), theme: "danger" });
        } finally {
            setLoading(false);
        }
    }, [demo, load, notify]);

    useEffect(() => {
        void refresh();
    }, [refresh]);

    const remove = async ({ id, payee }: RecurringSchedule) => {
        if (!window.confirm(`Delete ${payee || "this schedule"}? Existing transactions will stay.`))
            return;
        try {
            await api.deleteRecurring(id);
            setRows((current) => current.filter((row) => row.id !== id));
        } catch (error) {
            notify({ title: "Failed to delete schedule", content: String(error), theme: "danger" });
        }
    };

    if (!snapshot) return null;
    const accounts = new Map(snapshot.accounts.map((account) => [account.id, account.name]));
    const categories = new Map(snapshot.categories.map((category) => [category.id, category.name]));

    return (
        <div className="fade-in">
            <div className="budget-toolbar recurring-toolbar">
                <div>
                    <h1 className="page-title">Recurring transactions</h1>
                    <p className="recurring-subtitle">
                        Create transactions automatically on a schedule.
                    </p>
                </div>
                <Button
                    leftSection={<Plus width={16} height={16} />}
                    onClick={() => setDialog("new")}
                    disabled={demo}
                >
                    Add schedule
                </Button>
            </div>
            {demo && (
                <div className="card recurring-empty">Schedules are unavailable in demo mode.</div>
            )}
            {!demo && !loading && rows.length === 0 && (
                <div className="card recurring-empty">No recurring transactions yet.</div>
            )}
            {!demo && rows.length > 0 && (
                <div className="card recurring-list">
                    {rows.map((row) => (
                        <div className="recurring-row" key={row.id}>
                            <div className="recurring-row__main">
                                <strong>{row.payee || "Recurring transaction"}</strong>
                                <span>
                                    {accounts.get(row.accountId)} ·{" "}
                                    {row.categoryId == null
                                        ? "Uncategorized"
                                        : categories.get(row.categoryId)}
                                </span>
                            </div>
                            <div className="recurring-row__schedule">
                                <span>
                                    {row.interval === 1
                                        ? row.frequency
                                        : `Every ${row.interval} ${row.frequency}`}
                                </span>
                                <small>{row.active ? `Next: ${row.nextDate}` : "Completed"}</small>
                            </div>
                            <Tag theme={row.autoCreate ? "success" : "info"}>
                                {row.autoCreate ? "automatic" : "reminder"}
                            </Tag>
                            <span
                                className={`recurring-row__amount num ${row.amount < 0 ? "expense" : "income"}`}
                            >
                                {money(row.amount)}
                            </span>
                            <div className="recurring-row__actions">
                                <button
                                    type="button"
                                    aria-label={`Edit ${row.payee || "schedule"}`}
                                    onClick={() => setDialog(row)}
                                >
                                    <Pencil width={16} height={16} />
                                </button>
                                <button
                                    type="button"
                                    aria-label={`Delete ${row.payee || "schedule"}`}
                                    onClick={() => void remove(row)}
                                >
                                    <TrashBin width={16} height={16} />
                                </button>
                            </div>
                        </div>
                    ))}
                </div>
            )}
            {dialog != null && (
                <ScheduleDialog
                    snapshot={snapshot}
                    schedule={dialog === "new" ? null : dialog}
                    onClose={() => setDialog(null)}
                    onSaved={() => {
                        setDialog(null);
                        setLoading(true);
                        void refresh();
                    }}
                />
            )}
        </div>
    );
}

function ScheduleDialog({
    snapshot,
    schedule,
    onClose,
    onSaved,
}: {
    snapshot: Snapshot;
    schedule: RecurringSchedule | null;
    onClose: () => void;
    onSaved: () => void;
}) {
    const notify = useStore((s) => s.notify);
    const [payee, setPayee] = useState(schedule?.payee ?? "");
    const [description, setDescription] = useState(schedule?.description ?? "");
    const [amount, setAmount] = useState(amountInput(schedule?.amount ?? -1000));
    const [accountId, setAccountId] = useState(
        String(schedule?.accountId ?? snapshot.accounts.find((a) => !a.archived)?.id ?? ""),
    );
    const [frequency, setFrequency] = useState(schedule?.frequency ?? "monthly");
    const [interval, setIntervalValue] = useState(String(schedule?.interval ?? 1));
    const start = useDateField(schedule?.startDate ?? today());
    const end = useDateField(schedule?.endDate ?? "");
    const [autoCreate, setAutoCreate] = useState(schedule?.autoCreate ?? true);
    const [busy, setBusy] = useState(false);
    const parsedAmount = parseRub(amount);
    const intervalError = useId();
    const parsedInterval = Number(interval);
    const validInterval =
        Number.isInteger(parsedInterval) && parsedInterval >= 1 && parsedInterval <= 366;
    const valid =
        accountId !== "" &&
        start.value !== "" &&
        !end.invalid &&
        (!end.value || end.value >= start.value) &&
        parsedAmount != null &&
        parsedAmount !== 0 &&
        validInterval;
    const incomeGroups = useMemo(
        () => new Set(snapshot.groups.filter((g) => g.kind === "income").map((g) => g.id)),
        [snapshot.groups],
    );
    const income = (parsedAmount ?? 0) > 0;
    const categoryOptions = snapshot.categories
        .filter(
            (category) =>
                (!category.archived || category.id === schedule?.categoryId) &&
                incomeGroups.has(category.groupId) === income,
        )
        .map((category) => ({ value: String(category.id), label: category.name }));
    const defaultCategory = categoryOptions[0]?.value ?? "";
    const [category, setCategory] = useState(
        schedule ? String(schedule.categoryId ?? "") : defaultCategory,
    );
    const categoryId =
        category === "" || categoryOptions.some((option) => option.value === category)
            ? category
            : defaultCategory;

    const save = async () => {
        if (!valid || busy) return;
        setBusy(true);
        try {
            const body: RecurringBody = {
                accountId: Number(accountId),
                categoryId: categoryId ? Number(categoryId) : null,
                payee: payee.trim(),
                description: description.trim(),
                amount: parsedAmount,
                frequency,
                interval: parsedInterval,
                startDate: start.value,
                endDate: end.value || null,
                autoCreate,
            };
            if (schedule) await api.updateRecurring(schedule.id, body);
            else await api.createRecurring(body);
            onSaved();
        } catch (error) {
            notify({
                title: schedule ? "Failed to update schedule" : "Failed to create schedule",
                content: String(error),
                theme: "danger",
            });
        } finally {
            setBusy(false);
        }
    };

    return (
        <AppDialog
            title={schedule ? "Edit recurring transaction" : "New recurring transaction"}
            onClose={onClose}
            applyText={schedule ? "Save changes" : "Create"}
            onApply={() => void save()}
            applyLoading={busy}
            applyDisabled={!valid}
        >
            <div className="recurring-form">
                <FTextInput
                    label="Payee"
                    value={payee}
                    onChange={(event) => setPayee(event.target.value)}
                    autoFocus
                />
                <FTextInput
                    label="Description (optional)"
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                />
                <FAmountInput label="Amount" value={amount} onChange={setAmount} />
                <FSelect
                    label="Account"
                    value={accountId}
                    onChange={setAccountId}
                    data={snapshot.accounts
                        .filter((a) => !a.archived || a.id === schedule?.accountId)
                        .map((a) => ({ value: String(a.id), label: a.name }))}
                />
                <FSelect
                    label="Category"
                    value={categoryId}
                    onChange={setCategory}
                    data={[{ value: "", label: "Uncategorized" }, ...categoryOptions]}
                />
                <div className="recurring-form__pair">
                    <FSelect
                        label="Frequency"
                        value={frequency}
                        onChange={(value) => setFrequency(frequencySchema.parse(value))}
                        data={FREQUENCIES}
                    />
                    <FTextInput
                        label="Every"
                        type="number"
                        min="1"
                        max="366"
                        step="1"
                        error={!validInterval}
                        aria-errormessage={validInterval ? undefined : intervalError}
                        value={interval}
                        onChange={(event) => setIntervalValue(event.target.value)}
                    />
                </div>
                {!validInterval && (
                    <Text id={intervalError} role="alert" c="var(--m-expense)" size="sm">
                        Enter a whole number from 1 to 366.
                    </Text>
                )}
                <DateField label="Starts" field={start} />
                <DateField label="Ends (optional)" field={end} />
                <Checkbox
                    checked={autoCreate}
                    onChange={(event) => setAutoCreate(event.currentTarget.checked)}
                    label="Create transactions automatically"
                />
            </div>
        </AppDialog>
    );
}
