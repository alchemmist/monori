import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Button } from "@mantine/core";
import { Plus, TrashBin } from "@gravity-ui/icons";
import { useStore } from "../store.js";
import { FTextInput } from "../ui/fields.jsx";
import InlineSelect from "../ui/InlineSelect.jsx";
import { exactAmountInput, money, parseExactRub } from "../format.js";
import { signedSplitAmount } from "../engine/splitAmounts.js";
import { PALETTE } from "../pages/chartTheme.js";
import Tab, { type TabCollapse } from "../ui/Tab.jsx";
import AllocationBar from "./AllocationBar.jsx";
import type { Id, Transaction } from "../types.js";

interface DraftPart {
    uid?: string;
    categoryId: Id | null;
    amount: string;
    comment: string;
}

interface SplitColorStyle extends CSSProperties {
    "--split-color": string;
}

const splitColorStyle = (color: string): SplitColorStyle => ({ "--split-color": color });

interface ValidAllocation {
    transactionId: Id;
    amounts: number[];
}

const blankPart = (): DraftPart => ({ categoryId: null, amount: "", comment: "" });

const evenAmounts = (total: number, count: number): number[] => {
    const base = Math.trunc(Math.abs(total) / count);
    return Array.from({ length: count }, (_, index) =>
        index === count - 1 ? Math.abs(total) - base * (count - 1) : base,
    );
};

interface SplitTabProps {
    collapse?: TabCollapse;
    transaction?: Transaction | null;
    onClose: () => void;
}

export default function SplitTransactionTab({ transaction, onClose, collapse }: SplitTabProps) {
    const [opened, setOpened] = useState(collapse?.collapsed !== true);
    if (!transaction) return null;
    if (!opened && collapse?.collapsed !== true) setOpened(true);
    return (
        <Tab
            onClose={onClose}
            collapse={collapse}
            persistKey="Split"
            title={`Split · ${transaction.description || "Transaction"}`}
            strip={`Split · ${transaction.description || `#${transaction.id}`}`}
            width={50}
        >
            {opened && <SplitEditor transaction={transaction} onClose={onClose} />}
        </Tab>
    );
}

function SplitEditor({ transaction, onClose }: { transaction: Transaction; onClose: () => void }) {
    const snapshot = useStore((s) => s.snapshot);
    const replaceTransactionSplits = useStore((s) => s.replaceTransactionSplits);
    const notify = useStore((s) => s.notify);
    if (!snapshot) throw new Error("Split editor requires a loaded snapshot");
    const [parts, setParts] = useState<DraftPart[]>([blankPart(), blankPart()]);
    const [saving, setSaving] = useState(false);
    const lastValidAllocation = useRef<ValidAllocation | null>(null);

    useEffect(() => {
        setParts(
            transaction.splits != null && transaction.splits.length > 0
                ? transaction.splits.map((part) => ({
                      ...(part.uid != null ? { uid: part.uid } : {}),
                      categoryId: part.categoryId,
                      amount: exactAmountInput(Math.abs(part.amount)),
                      comment: part.comment,
                  }))
                : evenAmounts(transaction.amount, 2).map((amount) => ({
                      ...blankPart(),
                      amount: exactAmountInput(amount),
                  })),
        );
        // A refreshed snapshot may replace the object while this dialog has an
        // unsaved draft. Only switching to another transaction resets it.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [transaction.id]);

    const categoryData = useMemo(() => {
        const wanted = transaction.amount < 0 ? "expense" : "income";
        return snapshot.groups
            .filter((group) => group.kind === wanted)
            .map((group) => ({
                group: group.name,
                options: snapshot.categories
                    .filter((category) => category.groupId === group.id && !category.archived)
                    .map((category) => ({ value: String(category.id), label: category.name })),
            }))
            .filter((section) => section.options.length);
    }, [snapshot.categories, snapshot.groups, transaction]);

    const totalMagnitude = Math.abs(transaction.amount);
    const parsed = parts.map((part) => {
        const amount = parseExactRub(part.amount);
        return amount == null ? null : Math.abs(amount);
    });
    const assigned = parsed.reduce<number>((sum, amount) => sum + (amount ?? 0), 0);
    const remainder = totalMagnitude - assigned;
    const allocationValid =
        remainder === 0 && parsed.every((amount) => amount != null && amount !== 0);
    if (allocationValid) {
        lastValidAllocation.current = {
            transactionId: transaction.id,
            amounts: parsed.filter((amount): amount is number => amount != null),
        };
    }
    const barAmounts =
        lastValidAllocation.current?.transactionId === transaction.id
            ? lastValidAllocation.current.amounts
            : evenAmounts(totalMagnitude, parts.length);
    const valid =
        parts.length >= 2 &&
        allocationValid &&
        parts.every(
            (part, index) =>
                part.categoryId != null && parsed[index] != null && parsed[index] !== 0,
        );

    if (totalMagnitude < 2) {
        return (
            <>
                <div className="split-editor__summary">
                    <span>Total</span>
                    <strong className="num">{money(transaction.amount)}</strong>
                </div>
                <p className="muted">This transaction amount is too small to split.</p>
            </>
        );
    }

    const change = (index: number, patch: Partial<DraftPart>) =>
        setParts((current) =>
            current.map((part, i) => (i === index ? { ...part, ...patch } : part)),
        );
    const changeAmount = (index: number, value: string) => {
        const amount = parseExactRub(value);
        if (amount == null || amount === 0) {
            change(index, { amount: value });
            return;
        }
        const magnitude = Math.abs(amount);
        const recipient = index === parts.length - 1 ? index - 1 : parts.length - 1;
        const basis =
            lastValidAllocation.current?.transactionId === transaction.id
                ? lastValidAllocation.current.amounts
                : parsed;
        const previous = basis[index] ?? 0;
        const recipientAmount = (basis[recipient] ?? 0) - (magnitude - previous);
        if (recipientAmount <= 0) {
            change(index, { amount: value });
            return;
        }
        setParts((current) =>
            current.map((part, partIndex) => {
                if (partIndex === index) return { ...part, amount: value };
                if (partIndex === recipient)
                    return { ...part, amount: exactAmountInput(recipientAmount) };
                return part;
            }),
        );
    };
    const splitEvenly = () => {
        const amounts = evenAmounts(totalMagnitude, parts.length);
        setParts((current) =>
            current.map((part, index) => {
                return { ...part, amount: exactAmountInput(amounts[index]!) };
            }),
        );
    };
    const changeAllocations = (amounts: number[]) =>
        setParts((current) =>
            current.map((part, index) => ({ ...part, amount: exactAmountInput(amounts[index]!) })),
        );
    const addPart = () => {
        const amounts = evenAmounts(totalMagnitude, parts.length + 1);
        setParts((current) => [
            ...current.map((part, index) => ({
                ...part,
                amount: exactAmountInput(amounts[index]!),
            })),
            { ...blankPart(), amount: exactAmountInput(amounts[parts.length]!) },
        ]);
    };
    const removePart = (index: number) => {
        const removed = parsed[index] ?? 0;
        setParts((current) => {
            const next = current.filter((_, partIndex) => partIndex !== index);
            const recipient = Math.min(index, next.length - 1);
            return next.map((part, partIndex) =>
                partIndex === recipient
                    ? {
                          ...part,
                          amount: exactAmountInput(
                              Math.abs(parseExactRub(part.amount) ?? 0) + removed,
                          ),
                      }
                    : part,
            );
        });
    };
    const save = async () => {
        if (!valid) return;
        setSaving(true);
        try {
            await replaceTransactionSplits(
                transaction.id,
                parts.map((part, index) => ({
                    ...(part.uid != null ? { uid: part.uid } : {}),
                    categoryId: part.categoryId ?? 0,
                    amount: signedSplitAmount(parsed[index] ?? 0, transaction.amount),
                    comment: part.comment.trim(),
                })),
            );
            notify({ title: "Transaction split", theme: "success" });
            onClose();
        } catch (error) {
            notify({
                title: "Failed to split transaction",
                content: String(error),
                theme: "danger",
            });
        } finally {
            setSaving(false);
        }
    };
    const removeSplit = async () => {
        setSaving(true);
        try {
            await replaceTransactionSplits(transaction.id, []);
            notify({ title: "Split removed", theme: "success" });
            onClose();
        } catch (error) {
            notify({ title: "Failed to remove split", content: String(error), theme: "danger" });
        } finally {
            setSaving(false);
        }
    };

    return (
        <>
            <div className="split-editor__summary">
                <span>Total</span>
                <strong className="num">{money(transaction.amount)}</strong>
            </div>
            <AllocationBar
                amounts={barAmounts}
                total={totalMagnitude}
                colors={PALETTE}
                onChange={changeAllocations}
            />
            <div className="split-editor__parts">
                {parts.map((part, index) => (
                    <div
                        className="split-editor__part"
                        key={index}
                        style={splitColorStyle(PALETTE[index % PALETTE.length] ?? "transparent")}
                    >
                        <span className="split-editor__swatch" aria-hidden="true" />
                        <InlineSelect
                            searchable
                            placeholder="Category"
                            value={part.categoryId == null ? null : String(part.categoryId)}
                            onChange={(value) =>
                                change(index, { categoryId: value ? +value : null })
                            }
                            data={categoryData}
                        />
                        <FTextInput
                            aria-label={`Part ${index + 1} amount`}
                            value={part.amount}
                            onChange={(event) => changeAmount(index, event.target.value)}
                            placeholder="0.00"
                        />
                        <FTextInput
                            aria-label={`Part ${index + 1} comment`}
                            value={part.comment}
                            onChange={(event) => change(index, { comment: event.target.value })}
                            placeholder="Comment"
                        />
                        <Button
                            variant="subtle"
                            aria-label={`Remove part ${index + 1}`}
                            disabled={parts.length <= 2}
                            onClick={() => removePart(index)}
                        >
                            <TrashBin width={14} />
                        </Button>
                    </div>
                ))}
            </div>
            <div
                className={`split-editor__remainder${remainder === 0 ? " split-editor__remainder_done" : ""}`}
            >
                {remainder === 0 ? "Fully assigned" : `${money(remainder)} left to assign`}
            </div>
            <div className="split-editor__actions">
                <Button
                    variant="default"
                    leftSection={<Plus width={14} />}
                    disabled={parts.length >= totalMagnitude}
                    onClick={addPart}
                >
                    Add part
                </Button>
                <Button variant="default" onClick={splitEvenly}>
                    Split evenly
                </Button>
                {(transaction.splits?.length ?? 0) > 0 && (
                    <Button
                        className="split-editor__remove"
                        variant="subtle"
                        color="var(--m-expense)"
                        loading={saving}
                        onClick={() => void removeSplit()}
                    >
                        Remove split
                    </Button>
                )}
                <Button loading={saving} disabled={!valid} onClick={() => void save()}>
                    Save split
                </Button>
            </div>
        </>
    );
}
