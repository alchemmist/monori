import { ledgerShortcut, selectAllShortcut, needsExpansion } from "../ledgerControls.js";
import { useEffectEvent, useEffect, useMemo, useRef, useState } from "react";
import { Menu } from "@mantine/core";
import { useLedgerReloadScroll } from "../useLedgerReloadScroll.js";
import { transactionCsv } from "../transactionCsv.js";
import { useLedgerSelection } from "../useLedgerSelection.js";
import "../budget.css";
import "../transfers.css";
import type { Id, Transaction } from "../../types.js";

import { transactionActions } from "./transactionActions.jsx";
import type { ControlsModel } from "./useTransactionControls.js";
import type { QueryResultModel } from "./useTransactionQuery.js";
import { useBulkSelection, type BulkSelectionModel } from "./useBulkSelection.js";
export function useTransactionInteractions(
    createRule: ((ids: number[]) => void) | undefined,
    controls: ControlsModel,
    queryResult: QueryResultModel,
    bulk: BulkSelectionModel,
) {
    const {
        snapshot,
        txProgress,
        hiddenTx,
        notify,
        linkedRows,
        linkFailed,
        setFocusId,
        clearFocusLater,
        loadingLink,
        pair,
        pairRange,
        customRange,
        showHidden,
        loadingHidden,
        setSelected,
        unmerging,
        merging,
        setMerging,
        expanded,
        setExpanded,
        bulkBusy,
        bodyRef,
        rowH,
        acctById,
        catById,
    } = controls;
    const { partial, native, combined, view, items } = queryResult;
    const { selectionKeys, selectionMembers, selected, bulkSelection, canMerge, hasSelection } =
        bulk;
    const [menuId, setMenuId] = useState<Id | string | null>(null);
    const timer = useRef<number | undefined>(undefined);
    const disabled = hasSelection || bulkBusy || unmerging;
    if (merging && !canMerge) setMerging(false);
    if (disabled && menuId !== null) setMenuId(null);
    useEffect(() => () => window.clearTimeout(timer.current), [disabled]);
    const close = () => {
        window.clearTimeout(timer.current);
        setMenuId(null);
    };
    const leave = () => {
        window.clearTimeout(timer.current);
        timer.current = window.setTimeout(close, 160);
    };
    const { handlers, onCheckboxChange } = useLedgerSelection(
        selectionKeys,
        selected,
        setSelected,
        rowH,
    );
    const withMenu = (id: Id | string, checkbox: React.ReactNode) => (
        <>
            <span
                className="tx-check"
                onPointerEnter={(event) => {
                    if (disabled || event.pointerType === "touch" || event.buttons) return;
                    window.clearTimeout(timer.current);
                    if (menuId === id) return;
                    setMenuId(null);
                    timer.current = window.setTimeout(() => setMenuId(id), 120);
                }}
                onPointerLeave={leave}
            >
                {checkbox}
            </span>
            {menuId === id && (
                <Menu
                    opened
                    onClose={close}
                    position="right-start"
                    offset={5}
                    radius="md"
                    trapFocus={false}
                    returnFocus={false}
                    transitionProps={{ duration: 0 }}
                >
                    <Menu.Target>
                        <span aria-hidden="true" className="tx-menu-anchor" />
                    </Menu.Target>
                    <Menu.Dropdown
                        className="glass tx-row-menu"
                        aria-label="Transaction actions"
                        onPointerEnter={() => window.clearTimeout(timer.current)}
                        onPointerLeave={leave}
                    >
                        <HoverActions
                            id={id}
                            controls={controls}
                            queryResult={queryResult}
                            createRule={createRule}
                        />
                    </Menu.Dropdown>
                </Menu>
            )}
        </>
    );
    const legBox = (id: number, pair: string) =>
        withMenu(
            id,
            <input
                type="checkbox"
                aria-label={`Select transaction ${id}`}
                checked={selected.has(pair) || selected.has(id)}
                onChange={() => {
                    const legs = selectionMembers.get(pair);
                    if (!Array.isArray(legs)) return;
                    const next = new Set(selected);
                    if (next.delete(pair)) {
                        for (const other of legs) if (other !== id) next.add(other);
                    } else if (!next.delete(id)) {
                        next.add(id);
                        if (legs.every((leg) => next.has(leg))) {
                            for (const leg of legs) next.delete(leg);
                            next.add(pair);
                        }
                    }
                    setSelected(next);
                }}
            />,
        );
    const selectionBox = (index: number) => {
        const id = selectionKeys.at(index);
        if (id == null) return null;
        const checkbox = (
            <input
                type="checkbox"
                data-selection-index={index}
                aria-label={`Select ${typeof id === "string" ? "transfer" : "transaction"} ${id}`}
                checked={selected.has(id)}
                ref={(node) => {
                    if (node && typeof id === "string" && expanded.has(id)) {
                        const legs = selectionMembers.get(id);
                        node.indeterminate =
                            Array.isArray(legs) && legs.some((leg) => selected.has(leg));
                    }
                }}
                onChange={(event) => onCheckboxChange(id, event.nativeEvent)}
            />
        );
        return withMenu(id, checkbox);
    };

    const toggleTransfer = (transferId: string) =>
        setExpanded((prev) => {
            const next = new Set(prev);
            if (!next.delete(transferId)) next.add(transferId);
            return next;
        });

    const toggleSplit = (txId: Id) =>
        setExpanded((previous) => {
            const next = new Set(previous);
            const key = `s${txId}`;
            if (!next.delete(key)) next.add(key);
            return next;
        });

    const jumpToTransaction = (txId: Id) => {
        const target = document.querySelector(`[data-transaction-id="${txId}"]`);
        if (target) {
            target.scrollIntoView({ behavior: "smooth", block: "center" });
            return;
        }
        const index = view
            ? selectionKeys.indexOf(txId)
            : items.findIndex(
                  (item) => (item.kind === "tx" || item.kind === "leg") && item.tx.id === txId,
              );
        const body = bodyRef.current;
        if (index < 0 || !body) {
            notify({ title: "Linked transaction is hidden by the current filters" });
            return;
        }
        const rowsTop = body.getBoundingClientRect().top + window.scrollY;
        window.scrollTo({
            top: rowsTop + index * rowH - window.innerHeight / 2,
            behavior: "smooth",
        });
    };

    const loadingState = () => {
        const pending =
            txProgress !== null ||
            (showHidden && loadingHidden && hiddenTx === null) ||
            (loadingLink && !linkFailed);
        const incomplete =
            (showHidden && hiddenTx === null) ||
            partial !== undefined ||
            (!native && snapshot.transactions.length < (snapshot.transactionsTotal ?? 0));
        return { pending, incomplete };
    };
    const { pending, incomplete } = loadingState();
    const restoring = useLedgerReloadScroll(pending, incomplete);

    const handleSelectionKey = useEffectEvent((event: KeyboardEvent) => {
        if (event.key === "Escape") {
            if (hasSelection && !event.repeat && ledgerShortcut(event)) setSelected(new Set());
            return;
        }
        if (!selectAllShortcut(event)) return;
        event.preventDefault();
        if (event.repeat) return;
        window.getSelection()?.removeAllRanges();
        if (pending || incomplete) {
            notify({ title: "Select all is unavailable until all transactions are loaded" });
            return;
        }
        setSelected(new Set(selectionMembers.keys()));
    });
    const { summaryRows, selectionActions } = useActions(createRule, controls, queryResult, bulk);
    const summaryAmount = useMemo(
        () =>
            bulkSelection?.amount ??
            (view && !selected.size
                ? view.amount
                : summaryRows.reduce((sum, tx) => sum + tx.amount, 0)),
        [summaryRows, view, selected, bulkSelection],
    );
    const copySelected = useEffectEvent((event: ClipboardEvent) => {
        if (!selected.size || !event.clipboardData || !ledgerShortcut(event)) return;
        const text = window.getSelection();
        if (text && !text.isCollapsed && text.anchorNode?.parentElement?.closest(".tx-summary"))
            return;
        event.clipboardData.setData(
            "text/plain",
            transactionCsv(bulkSelection?.read() ?? summaryRows, acctById, catById),
        );
        event.preventDefault();
    });
    useEffect(() => {
        document.addEventListener("keydown", handleSelectionKey);
        document.addEventListener("copy", copySelected);
        return () => {
            document.removeEventListener("keydown", handleSelectionKey);
            document.removeEventListener("copy", copySelected);
        };
    }, []);
    const jumped = useRef(restoring);
    const jumpToLinkedRow = useEffectEvent(jumpToTransaction);
    useEffect(() => {
        if (
            jumped.current ||
            linkedRows?.size !== 1 ||
            txProgress ||
            (showHidden && hiddenTx === null)
        )
            return;
        const [id] = linkedRows.ids;
        if (id === undefined) return;
        const row = view ? view.lookup(id) : combined.find((t) => t.id === id);
        if (!row) return;
        const transfer = row.transferId;
        if (needsExpansion(transfer, expanded)) {
            // Wait for the expanded row and its virtual position before jumping.
            setExpanded((prev) => new Set(prev).add(transfer));
            return;
        }
        jumped.current = true;
        setFocusId(id);
        clearFocusLater();
        jumpToLinkedRow(id);
    }, [
        setExpanded,
        setFocusId,
        linkedRows,
        txProgress,
        hiddenTx,
        showHidden,
        clearFocusLater,
        combined,
        view,
        expanded,
    ]);

    useEffect(() => {
        if (jumped.current || !pair || !pairRange || customRange !== undefined) return;
        jumped.current = true;
        jumpToTransaction(pair.out);
    });
    return {
        handlers,
        selectionActions,
        legBox,
        selectionBox,
        toggleTransfer,
        toggleSplit,
        jumpToTransaction,
        pending,
        incomplete,
        summaryRows,
        summaryAmount,
    };
}
export type InteractionsModel = ReturnType<typeof useTransactionInteractions>;

type CreateRule = ((ids: number[]) => void) | undefined;

function HoverActions({
    id,
    controls,
    queryResult,
    createRule,
}: {
    id: Id | string;
    controls: ControlsModel;
    queryResult: QueryResultModel;
    createRule: CreateRule;
}) {
    // Resolve the same actions as the dock without changing the ledger selection.
    const selection = useMemo(() => new Set([id]), [id]);
    const bulk = useBulkSelection({ ...controls, selection }, queryResult);
    const { selectionActions } = useActions(createRule, controls, queryResult, bulk);
    return bulk.hasSelection ? selectionActions(true) : null;
}

function useActions(
    createRule: CreateRule,
    controls: ControlsModel,
    queryResult: QueryResultModel,
    bulk: BulkSelectionModel,
) {
    const { setUnmerging, splitTransfer, notify, collection } = controls;
    const { transferIds, selected, nativeSelection, expandedLegSelected, hasSelection } = bulk;
    const { filtered, items } = queryResult;
    const unmerge = async () => {
        setUnmerging(true);
        try {
            await splitTransfer(transferIds);
            notify({
                title: transferIds.length === 1 ? "Transfer split" : "Transfers split",
                theme: "success",
            });
        } catch (e) {
            notify({
                title: "Unmerge needs attention",
                theme: "danger",
                content: e instanceof Error ? e.message : String(e),
            });
        } finally {
            setUnmerging(false);
        }
    };

    const summaryRows = useMemo(() => {
        if (nativeSelection) return nativeSelection;
        if (!selected.size) return filtered;
        // Walk the full sorted ledger, never the mounted window or expanded child rows.
        const rows: Transaction[] = [];
        for (const item of items) {
            if (item.kind === "transfer" && selected.has(item.transferId))
                rows.push(item.out, item.in);
            if ((item.kind === "tx" || item.kind === "leg") && selected.has(item.tx.id))
                rows.push(item.tx);
        }
        return rows;
    }, [filtered, items, selected, nativeSelection]);
    const selectionState = () => {
        const partialTransfer =
            expandedLegSelected ||
            (collection &&
                hasSelection &&
                summaryRows.some((t) => t.transferId != null && selected.has(t.id)));
        return { partialTransfer };
    };
    const { partialTransfer } = selectionState();
    const selectionActions = transactionActions(
        { createRule, unmerge, summaryRows, partialTransfer },
        controls,
        queryResult,
        bulk,
    );
    return { selectionActions, summaryRows };
}
