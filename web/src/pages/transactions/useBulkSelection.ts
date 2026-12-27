import { useMemo } from "react";
import { api } from "../../api.js";
import "../budget.css";
import "../transfers.css";
import type { Id, Transaction } from "../../types.js";

import type { ControlsModel } from "./useTransactionControls.js";
import type { QueryResultModel } from "./useTransactionQuery.js";
export function useBulkSelection(controls: ControlsModel, queryResult: QueryResultModel) {
    const {
        hideTx,
        unhideTx,
        deleteTransferWithLegs,
        bulkTransactions,
        notify,
        setCopied,
        clearCopyLater,
        cancelCopyTimer,
        collection,
        showHidden,
        showTransfers,
        selection,
        setSelected,
        expanded,
        setDeleting,
        setBulkBusy,
        activeAccounts,
    } = controls;
    const { view, items } = queryResult;
    // Numeric keys select single rows, including expanded legs. String keys select whole pairs.
    const { selectionKeys, selectionMembers } = useMemo(() => {
        if (view) return view;
        const selectionMembers = new Map<Id | string, Id | Id[]>();
        const selectionKeys = items.map((item) => {
            if (item.kind === "transfer") {
                selectionMembers.set(item.transferId, [item.out.id, item.in.id]);
                return item.transferId;
            }
            if (item.kind === "tx" && (item.tx.transferId == null || collection)) {
                selectionMembers.set(item.tx.id, item.tx.id);
                return item.tx.id;
            }
            return null;
        });
        return { selectionKeys, selectionMembers };
    }, [items, view, collection]);
    const legParents = useMemo(() => {
        const parents = new Map<number, string>();
        for (const pair of expanded) {
            if (!selectionMembers.has(pair)) continue;
            const legs = selectionMembers.get(pair);
            if (Array.isArray(legs)) for (const id of legs) parents.set(id, pair);
        }
        return parents;
    }, [expanded, selectionMembers]);
    const selected = useMemo(() => {
        const visible = new Set(
            [...selection].filter((id) => {
                const parent = typeof id === "number" ? legParents.get(id) : undefined;
                return parent !== undefined ? !selection.has(parent) : selectionMembers.has(id);
            }),
        );
        return visible.size === selection.size ? selection : visible;
    }, [selection, selectionMembers, legParents]);
    const expandedLegSelected = [...selected].some(
        (id) => typeof id === "number" && legParents.has(id),
    );
    if (selected !== selection) setSelected(selected);
    const transferIds = useMemo(
        () => [...selected].filter((id) => typeof id === "string"),
        [selected],
    );
    const bulkSelection = useMemo(
        // Collections may include standalone transfer legs. Inspect the rows
        // before offering actions that require complete transfers.
        () =>
            selected.size > 32 && !showHidden && !(collection && showTransfers)
                ? view?.bulk(selected)
                : undefined,
        [selected, view, showHidden, collection, showTransfers],
    );
    const nativeSelection = useMemo(
        () => (selected.size && !bulkSelection ? view?.selectedRows(selected) : undefined),
        [selected, view, bulkSelection],
    );
    const chosen = useMemo(
        () =>
            nativeSelection?.filter((t) => t.transferId == null) ??
            (selected.size
                ? items.flatMap((item) =>
                      item.kind === "tx" && item.tx.transferId == null && selected.has(item.tx.id)
                          ? [item.tx]
                          : [],
                  )
                : []),
        [items, selected, nativeSelection],
    );
    const transferCandidates = () => {
        const outgoing = chosen.find((t) => t.amount < 0);
        const incoming = chosen.find((t) => t.amount > 0);
        const single = selected.size === 1 && chosen[0]?.hidden !== true ? chosen[0] : undefined;
        const hasOtherAccount = (id: Id) => activeAccounts.some((a) => a.id !== id);
        const noRefund = (t: Transaction) =>
            t.refundOfId == null && (t.refundIds?.length ?? 0) === 0;
        const transferEligible = (t: Transaction) =>
            t.hidden !== true &&
            (t.splits?.length ?? 0) === 0 &&
            t.source !== "adjustment" &&
            t.amount !== 0 &&
            noRefund(t);
        return { outgoing, incoming, single, hasOtherAccount, noRefund, transferEligible };
    };
    const { outgoing, incoming, single, hasOtherAccount, noRefund, transferEligible } =
        transferCandidates();
    const transferActions = () => {
        const canConvert =
            single !== undefined && transferEligible(single) && hasOtherAccount(single.accountId);
        // The merge dialog can move one leg to another active account.
        const canMerge =
            selected.size === 2 &&
            outgoing !== undefined &&
            incoming !== undefined &&
            chosen.every(transferEligible) &&
            (outgoing.accountId !== incoming.accountId || hasOtherAccount(outgoing.accountId));
        return { canConvert, canMerge };
    };
    const { canConvert, canMerge } = transferActions();
    const splitEligibility = () => {
        const canSplit =
            transferIds.length === 0 &&
            (bulkSelection?.splittable ??
                chosen.every((t) => t.hidden !== true && Math.abs(t.amount) >= 2 && noRefund(t)));
        return { canSplit };
    };
    const { canSplit } = splitEligibility();
    const runBulk = async (action: "hide" | "unhide" | "delete", rows: Transaction[]) => {
        setBulkBusy(true);
        try {
            const pair = rows[0]?.transferId;
            if (
                action === "delete" &&
                pair != null &&
                rows.length === 2 &&
                rows[1]?.transferId === pair
            ) {
                await deleteTransferWithLegs(pair);
            } else {
                await bulkTransactions(
                    action,
                    rows.map((t) => t.id),
                    rows.map((t) => t.transferId ?? null),
                );
            }
            setSelected(new Set());
            setDeleting(null);
            if (action === "delete")
                notify({
                    title: `${rows.length} transaction${rows.length === 1 ? "" : "s"} deleted`,
                    theme: "success",
                });
        } catch (error) {
            setDeleting(null);
            notify({
                title: `Failed to ${action} transactions`,
                theme: "danger",
                content: String(error),
            });
        } finally {
            setBulkBusy(false);
        }
    };
    const selectionVisibility = () => {
        const restore = chosen.length > 0 && chosen.every((t) => t.hidden === true);
        const hasHidden = chosen.some((t) => t.hidden === true);
        const mixedVisibility = !restore && hasHidden;
        return { restore, mixedVisibility, hasHidden };
    };
    const { restore, mixedVisibility, hasHidden } = selectionVisibility();
    const changeVisibility = () => {
        if (bulkSelection) {
            void runBulk("hide", bulkSelection.read());
            return;
        }
        if (chosen.length > 1) {
            void runBulk(restore ? "unhide" : "hide", chosen);
            return;
        }
        const update = restore ? unhideTx : hideTx;
        update(chosen[0]!.id);
        setSelected(new Set());
    };
    const copyLink = async () => {
        const ids = [...selected].flatMap((id) =>
            typeof id === "number" ? id : selectionMembers.get(id)!,
        );
        try {
            const { link: key } = await api.createTransactionLink(ids);
            const url = new URL("/transactions", window.location.origin);
            url.searchParams.set("selection", key);
            await navigator.clipboard.writeText(url.href);
            setCopied(true);
            cancelCopyTimer();
            clearCopyLater();
            notify({
                title: `Link to ${ids.length} transaction${ids.length === 1 ? "" : "s"} copied`,
            });
        } catch {
            notify({ title: "Could not copy transaction link" });
        }
    };
    const hasSelection = selected.size > 0;

    return {
        selectionKeys,
        selectionMembers,
        selected,
        expandedLegSelected,
        transferIds,
        bulkSelection,
        nativeSelection,
        chosen,
        outgoing,
        incoming,
        single,
        canConvert,
        canMerge,
        canSplit,
        runBulk,
        restore,
        mixedVisibility,
        hasHidden,
        changeVisibility,
        copyLink,
        hasSelection,
    };
}
export type BulkSelectionModel = ReturnType<typeof useBulkSelection>;
