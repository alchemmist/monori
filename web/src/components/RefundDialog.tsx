import { Button, Stack } from "@mantine/core";
import { useEffect, useEffectEvent, useState } from "react";
import { FSelect } from "../ui/fields.jsx";
import AppDialog from "../ui/AppDialog.jsx";
import Txt from "../ui/Txt.jsx";
import { ApiConflict } from "../api.js";
import { useStore } from "../store.js";
import { fmtDate, money } from "../format.js";
import type { Id, Transaction } from "../types.js";

export default function RefundDialog({
    transaction,
    onClose,
}: {
    transaction: Transaction;
    onClose: () => void;
}) {
    const { refundSuggestions, linkRefund, notify, load } = useStore();
    const categories = useStore((state) => state.snapshot?.categories);
    const [sourceUid, setSourceUid] = useState(transaction.splits?.[0]?.uid ?? "");
    const source = transaction.splits?.find((p) => p.uid === sourceUid);
    const [rows, setRows] = useState<Transaction[]>([]);
    const [originalId, setOriginalId] = useState(
        [transaction.refundOfId, transaction.refundPartId].filter(Boolean).join(":"),
    );
    const [includeAll, setIncludeAll] = useState(false);
    const [loading, setLoading] = useState(true);
    const [busy, setBusy] = useState(false);

    const recoverConflict = async () => {
        onClose();
        const error = await load({ preserveView: true });
        notify({
            title: "Split changed. Select the refund part again.",
            theme: "danger",
            content: error ?? "Transactions refreshed.",
        });
    };
    const recoverSuggestionConflict = useEffectEvent(recoverConflict);

    useEffect(() => {
        let active = true;
        void (
            sourceUid
                ? refundSuggestions(transaction.id, includeAll, sourceUid)
                : refundSuggestions(transaction.id, includeAll)
        )
            .then((suggestions) => {
                if (active) setRows(suggestions);
            })
            .catch((error: unknown) => {
                if (!active) return;
                if (sourceUid && error instanceof ApiConflict) {
                    void recoverSuggestionConflict();
                    return;
                }
                notify({
                    title: includeAll
                        ? "Failed to load eligible purchases"
                        : "Failed to load refund suggestions",
                    theme: "danger",
                    content: String(error),
                });
            })
            .finally(() => {
                if (active) setLoading(false);
            });
        return () => {
            active = false;
        };
    }, [includeAll, notify, refundSuggestions, transaction.id, sourceUid]);

    const apply = async () => {
        if (originalId === "") return;
        setBusy(true);
        try {
            const [purchase, part] = originalId.split(":");
            if (source) await linkRefund(transaction.id, Number(purchase) as Id, part, source);
            else if (part !== undefined)
                await linkRefund(transaction.id, Number(purchase) as Id, part);
            else await linkRefund(transaction.id, Number(purchase) as Id);
            notify({ title: "Refund linked", theme: "success" });
            onClose();
        } catch (error) {
            if (source && error instanceof ApiConflict) {
                await recoverConflict();
                return;
            }
            notify({ title: "Failed to link refund", theme: "danger", content: String(error) });
        } finally {
            setBusy(false);
        }
    };

    return (
        <AppDialog
            title="Mark as refund"
            onClose={onClose}
            applyText="Link refund"
            onApply={() => void apply()}
            applyLoading={busy}
            applyDisabled={originalId === ""}
        >
            <Stack gap="xs">
                <Txt block>
                    {fmtDate(transaction.date)} · {transaction.description || "no description"} ·{" "}
                    {money(transaction.amount, transaction.currency)}
                </Txt>
                {source && (
                    <>
                        <FSelect
                            label="Refund part"
                            value={sourceUid}
                            onChange={(uid) => {
                                setOriginalId("");
                                setRows([]);
                                setLoading(true);
                                setSourceUid(uid);
                            }}
                            data={(transaction.splits ?? []).map((p, index) => ({
                                value: p.uid ?? "",
                                label: `#${index + 1} · ${categories?.find((c) => c.id === p.categoryId)?.name ?? p.categoryId} · ${p.comment} · ${money(p.amount)}`,
                            }))}
                        />
                        <Txt block>
                            Linking moves {money(source.amount)} to a separate refund transaction
                            and leaves {money(transaction.amount - source.amount)} in this one.
                            Unlinking will not merge them.
                        </Txt>
                    </>
                )}
                <FSelect
                    label="Original purchase"
                    value={originalId === "" ? null : originalId}
                    onChange={setOriginalId}
                    data={rows.flatMap((row) => {
                        const label = `${fmtDate(row.date)} · ${row.description}`;
                        if (!row.splits || !Boolean(row.splits.length))
                            return [
                                {
                                    value: String(row.id),
                                    label: `${label} · ${money(-row.amount, row.currency)}`,
                                },
                            ];
                        return row.splits.map((part) => ({
                            value: `${row.id}:${part.uid ?? part.id}`,
                            label: `${label} · ${categories?.find((c) => c.id === part.categoryId)?.name ?? part.categoryId} · ${part.comment || `#${part.id}`} · ${money(-part.amount, row.currency)}`,
                        }));
                    })}
                    searchable
                    placeholder="Choose a purchase"
                />
                <Button
                    variant="subtle"
                    loading={loading}
                    disabled={busy}
                    onClick={() => {
                        setLoading(true);
                        setOriginalId("");
                        setIncludeAll((value) => !value);
                    }}
                >
                    {includeAll ? "Show suggestions" : "Show all eligible purchases"}
                </Button>
            </Stack>
        </AppDialog>
    );
}
