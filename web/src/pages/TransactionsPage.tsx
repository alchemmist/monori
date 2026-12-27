import { useTransactionControls } from "./transactions/useTransactionControls.js";
import { useTransactionQuery } from "./transactions/useTransactionQuery.js";
import { useBulkSelection } from "./transactions/useBulkSelection.js";
import { useTransactionInteractions } from "./transactions/useTransactionInteractions.jsx";
import { transactionRow } from "./transactions/transactionRow.jsx";
import { useTransactionFilters } from "./transactions/useTransactionFilters.jsx";
import { transactionToolbar } from "./transactions/transactionToolbar.jsx";
import { transactionMoney } from "./ledgerControls.js";
import { TransactionDock, DockAction } from "./TransactionDock.jsx";
import { localTables } from "../engine/localTable.js";
import { allColumns, selectionWidth } from "../components/transactionColumns.js";
import ReceiptDialog from "../components/ReceiptDialog.jsx";
import MergeTransferDialog from "../components/MergeTransferDialog.jsx";
import TransactionHeader from "../components/TransactionHeader.jsx";
import { Suspense, useDeferredValue, useLayoutEffect, useMemo, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import AppDialog from "../ui/AppDialog.jsx";
import {
    FileArrowDown,
    ArrowsRotateRight,
    ArrowRightArrowLeft,
    Binoculars,
    ArrowUpToLine,
    Plus,
} from "@gravity-ui/icons";
import { isDemo, useStore } from "../store.js";
import { fmtDate } from "../format.js";
import { useWindowedRows } from "../useWindowedRows.js";
import { useLedgerMotion } from "./useLedgerMotion.js";
import DeleteTxDialog from "../components/DeleteTxDialog.jsx";
import ConvertTransferDialog from "../components/ConvertTransferDialog.jsx";
import TransferDialog from "../components/TransferDialog.jsx";
import TransferRow from "../components/TransferRow.jsx";
import RefundDialog from "../components/RefundDialog.jsx";
import "./budget.css";
import "./transfers.css";

type TransactionsProps = { createRule?: (ids: number[]) => void };
export default function TransactionsPage(props: TransactionsProps) {
    const failed = useStore((state) => {
        const table = state.snapshot && localTables.get(state.snapshot);
        return table?.failed === true ? table : null;
    });
    // Keep the suspended list (including filters not yet synced to the URL)
    // mounted on retry. Only an explicit return to the cached view resets it.
    const [reset, setReset] = useState(0);
    const fallback = failed ? (
        <div role="alert">
            Transaction history is unavailable.
            <button onClick={() => void failed.resume()}>Retry loading history</button>
            <button
                onClick={() => {
                    setReset((value) => value + 1);
                    failed.dismissFailure();
                    useStore.setState({ txProgress: null });
                }}
            >
                Back to cached transactions
            </button>
        </div>
    ) : (
        <div aria-busy="true">Loading transactions…</div>
    );
    return (
        <Suspense fallback={fallback}>
            <TransactionList key={reset} {...props} />
        </Suspense>
    );
}
function TransactionList({ createRule }: TransactionsProps) {
    const controls = useTransactionControls();
    const {
        openTab,
        sort,
        setSort,
        visible,
        columns,
        transferring,
        setTransferring,
        setSelected,
        unmerging,
        merging,
        setMerging,
        expanded,
        deleting,
        setDeleting,
        bulkBusy,
        receiptTx,
        setReceiptTx,
        converting,
        setConverting,
        refunding,
        setRefunding,
        bodyRef,
        rowH,
        setRowH,
        showTop,
        accounts,
        activeAccounts,
        acctName,
    } = controls;
    const queryResult = useTransactionQuery(controls);
    const { local, view, currencyOf, filtered, items } = queryResult;
    const bulk = useBulkSelection(controls, queryResult);
    const {
        selectionKeys,
        selectionMembers,
        selected,
        expandedLegSelected,
        bulkSelection,
        outgoing,
        incoming,
        runBulk,
        hasSelection,
    } = bulk;
    const interactions = useTransactionInteractions(createRule, controls, queryResult, bulk);
    const {
        handlers,
        selectionActions,
        selectionBox,
        toggleTransfer,
        pending,
        incomplete,
        summaryRows,
        summaryAmount,
    } = interactions;
    const rows = transactionRow(controls, queryResult, interactions);
    const { renderTxRow } = rows;
    // measure a real row once it's on screen so the spacer math matches the DOM
    useLayoutEffect(() => {
        const row = bodyRef.current?.querySelector("tr.cat-row");
        const h = row?.getBoundingClientRect().height;
        if (h != null && h !== 0 && Math.abs(h - rowH) > 0.5) setRowH(h);
    }, [bodyRef, setRowH, selectionKeys.length, rowH]);

    const range = useWindowedRows({
        count: selectionKeys.length,
        rowHeight: rowH,
        anchorRef: bodyRef,
    });
    // Keep the mounted spacers while the next encrypted window suspends.
    // Hiding the entire table for a read would reset the document scroll.
    const stable = useMemo(
        () => ({
            start: range.start,
            end: range.end,
            padTop: range.padTop,
            padBottom: range.padBottom,
        }),
        [range.start, range.end, range.padTop, range.padBottom],
    );
    const deferred = useDeferredValue(stable);
    const { start, end, padTop, padBottom } = local ? deferred : stable;
    useLedgerMotion(bodyRef, selectionKeys, start, end, rowH);
    const visibleRows = useMemo(
        () => view?.slice(start, end) ?? items.slice(start, end),
        [view, items, start, end],
    );

    // a new filter/search jumps back to the top so you're never left staring at
    // a blank gap where you'd scrolled past the (now shorter) list
    const resetScroll =
        <T,>(fn: Dispatch<SetStateAction<T>>) =>
        (value: T) => {
            window.scrollTo({ top: 0 });
            fn(value);
        };

    const filters = useTransactionFilters(resetScroll, controls, queryResult);
    const toolbar = transactionToolbar(resetScroll, controls, queryResult, filters);
    const { renderToolbar } = toolbar;
    const renderTable = () => (
        <>
            <div className="card tx-table">
                <table
                    className="budget-grid tx-grid ledger-grid"
                    style={{
                        minWidth: columns.reduce(
                            (sum, c) =>
                                sum +
                                (columns.length === allColumns.length ? (c.width ?? 140) : c.min),
                            selectionWidth,
                        ),
                    }}
                >
                    <TransactionHeader
                        key={visible.join(".")}
                        columns={columns}
                        selection={
                            <input
                                type="checkbox"
                                aria-label={
                                    hasSelection
                                        ? "Deselect all transactions"
                                        : "Select all transactions"
                                }
                                disabled={!selectionMembers.size}
                                checked={
                                    hasSelection &&
                                    !expandedLegSelected &&
                                    selected.size === selectionMembers.size
                                }
                                ref={(node) => {
                                    if (node)
                                        node.indeterminate =
                                            hasSelection &&
                                            (expandedLegSelected ||
                                                selected.size < selectionMembers.size);
                                }}
                                onChange={() =>
                                    setSelected(
                                        hasSelection ? new Set() : new Set(selectionMembers.keys()),
                                    )
                                }
                            />
                        }
                        sort={sort}
                        onSort={resetScroll(setSort)}
                    />
                    <tbody ref={bodyRef} {...handlers}>
                        {padTop > 0 && (
                            <tr aria-hidden="true">
                                <td
                                    colSpan={columns.length + 1}
                                    style={{ height: padTop, padding: 0, border: 0 }}
                                />
                            </tr>
                        )}
                        {visibleRows.map((item, index) =>
                            item.kind === "transfer" ? (
                                <TransferRow
                                    visible={visible}
                                    key={item.key}
                                    item={item}
                                    selection={selectionBox(start + index)}
                                    accountName={(id) => acctName.get(id) ?? "—"}
                                    expanded={expanded.has(item.transferId)}
                                    onToggle={() => toggleTransfer(item.transferId)}
                                />
                            ) : (
                                renderTxRow(
                                    item.tx,
                                    start + index,
                                    item.kind === "leg" || item.kind === "split",
                                    item.kind === "split",
                                )
                            ),
                        )}
                        {padBottom > 0 && (
                            <tr aria-hidden="true">
                                <td
                                    colSpan={columns.length + 1}
                                    style={{ height: padBottom, padding: 0, border: 0 }}
                                />
                            </tr>
                        )}
                        {(view?.count ?? filtered.length) === 0 && (
                            <tr>
                                <td
                                    colSpan={columns.length + 1}
                                    style={{
                                        textAlign: "center",
                                        color: "var(--m-text-faint)",
                                        height: 80,
                                    }}
                                >
                                    Nothing found
                                </td>
                            </tr>
                        )}
                    </tbody>
                </table>
            </div>
        </>
    );
    const renderTransferDialogs = () => (
        <>
            {transferring && (
                <TransferDialog accounts={accounts} onClose={() => setTransferring(false)} />
            )}
            {merging && outgoing && incoming && (
                <MergeTransferDialog
                    out={outgoing}
                    incoming={incoming}
                    onClose={() => setMerging(false)}
                    onMerged={() => {
                        setMerging(false);
                        setSelected(new Set());
                    }}
                />
            )}
            {converting && (
                <ConvertTransferDialog
                    transaction={converting}
                    accounts={accounts}
                    onClose={() => setConverting(null)}
                />
            )}
            {refunding && (
                <RefundDialog transaction={refunding} onClose={() => setRefunding(null)} />
            )}
        </>
    );
    const renderDeleteDialog = () =>
        deleting &&
        (deleting.length === 1 && deleting[0]!.hidden !== true ? (
            <DeleteTxDialog tx={deleting[0]!} onClose={() => setDeleting(null)} />
        ) : (
            <AppDialog
                title={`Delete ${deleting.length} transaction${deleting.length === 1 ? "" : "s"}?`}
                applyText="Delete"
                applyDanger
                applyLoading={bulkBusy}
                onClose={() => {
                    if (!bulkBusy) setDeleting(null);
                }}
                onApply={() => void runBulk("delete", deleting)}
            >
                <p>
                    {deleting.some((t) => t.transferId != null) && (
                        <strong>Both sides of each selected transfer will be deleted. </strong>
                    )}
                    This permanently removes the selected transactions and updates your totals. This
                    cannot be undone.
                </p>
                {deleting.slice(0, 3).map((t) => (
                    <div key={t.id}>
                        {fmtDate(t.date)} · {t.description || "No description"} ·{" "}
                        {transactionMoney(t.amount)}
                    </div>
                ))}
                {deleting.length > 3 && <div>and {deleting.length - 3} more</div>}
            </AppDialog>
        ));
    const renderDock = () => (
        <>
            <TransactionDock>
                {activeAccounts.length > 0 && (
                    <DockAction
                        label="Add transaction"
                        icon={Plus}
                        onClick={() => openTab("tx-new", {}, "tx-new")}
                    />
                )}
                {activeAccounts.length > 1 && (
                    <>
                        <DockAction
                            label="Transfer"
                            tooltip="Create a transfer"
                            icon={ArrowRightArrowLeft}
                            onClick={() => setTransferring(true)}
                        />
                        <DockAction
                            label="Find transfers"
                            tooltip="Find matching transfer pairs"
                            icon={Binoculars}
                            onClick={() => openTab("find-transfers", {}, "find-transfers")}
                        />
                    </>
                )}
                <DockAction
                    label="Import statement"
                    icon={FileArrowDown}
                    onClick={() => openTab("statement-import", {}, "statement-import")}
                />
                {!isDemo() && (
                    <DockAction
                        label="FNS receipts"
                        tooltip="Connect and sync FNS receipts"
                        icon={ArrowsRotateRight}
                        onClick={() => openTab("fns-sync", {}, "fns-sync")}
                    />
                )}
                {hasSelection && !bulkBusy && !unmerging && (
                    <div className="tx-dock-context">{selectionActions(false)}</div>
                )}
            </TransactionDock>
        </>
    );
    const renderSummary = () => (
        <>
            <div className="glass tx-summary" role="group" aria-label="Transaction summary">
                <span>
                    {hasSelection ? "Selected" : pending || incomplete ? "Loaded" : "Count"}{" "}
                    <b>
                        {bulkSelection?.ids.length ??
                            (view && !selected.size ? view.count : summaryRows.length)}
                    </b>
                </span>
                <span>
                    Sum <b>{transactionMoney(summaryAmount)}</b>
                </span>
            </div>
        </>
    );

    return (
        <>
            {receiptTx && (
                <ReceiptDialog
                    tx={receiptTx}
                    accountCurrency={currencyOf({ accountId: receiptTx.accountId })}
                    onClose={() => setReceiptTx(null)}
                />
            )}
            <div className="fade-in tx-ledger">
                {renderToolbar()}

                {renderTable()}
                {showTop && (
                    <button
                        type="button"
                        className="scroll-top"
                        aria-label="Back to top"
                        title="Back to top"
                        onClick={() => {
                            // honour reduced-motion: jump instantly instead of panning
                            const reduce = window.matchMedia(
                                "(prefers-reduced-motion: reduce)",
                            ).matches;
                            window.scrollTo({ top: 0, behavior: reduce ? "auto" : "smooth" });
                        }}
                    >
                        <ArrowUpToLine width={18} height={18} />
                    </button>
                )}

                {renderTransferDialogs()}
                {renderDeleteDialog()}
            </div>
            {renderDock()}
            {renderSummary()}
        </>
    );
}
