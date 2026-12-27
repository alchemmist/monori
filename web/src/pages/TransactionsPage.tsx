import { useTransactionControls } from "./transactions/useTransactionControls.js";
import { useTransactionQuery } from "./transactions/useTransactionQuery.js";
import { useBulkSelection } from "./transactions/useBulkSelection.js";
import { useTransactionInteractions } from "./transactions/useTransactionInteractions.jsx";
import { transactionRow } from "./transactions/transactionRow.jsx";
import { transactionMoney } from "./ledgerControls.js";
import { TransactionDock, DockAction } from "./TransactionDock.jsx";
import TransactionCount from "../components/TransactionCount.jsx";
import { localTables } from "../engine/localTable.js";
import { allColumns, allLabels, selectionWidth } from "../components/transactionColumns.js";
import ReceiptDialog from "../components/ReceiptDialog.jsx";
import MergeTransferDialog from "../components/MergeTransferDialog.jsx";
import TransactionHeader from "../components/TransactionHeader.jsx";
import {
    Suspense,
    useDeferredValue,
    useEffect,
    useLayoutEffect,
    useMemo,
    useRef,
    useState,
} from "react";
import type { Dispatch, SetStateAction } from "react";
import { Button, CloseButton, Menu, Popover, Tooltip, UnstyledButton } from "@mantine/core";
import { FTextInput } from "../ui/fields.jsx";
import InlineSelect from "../ui/InlineSelect.jsx";
import AppDialog from "../ui/AppDialog.jsx";
import {
    Calendar,
    Wallet,
    Tags,
    CreditCard,
    CircleDollar,
    Calculator,
    FileArrowDown,
    ArrowsRotateRight,
    ArrowRightArrowLeft,
    Link,
    Binoculars,
    Check,
    Database,
    ArrowUpToLine,
    EyeSlash,
    Gear,
    Magnifier,
    Plus,
} from "@gravity-ui/icons";
import { isDemo, useStore } from "../store.js";
import { fmtDate } from "../format.js";
import { useWindowedRows } from "../useWindowedRows.js";
import { useLedgerMotion } from "./useLedgerMotion.js";
import TransactionAmountFilter from "../components/TransactionAmountFilter.jsx";
import TransactionDateFilter from "../components/TransactionDateFilter.jsx";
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
        snapshot,
        txProgress,
        hiddenTx,
        loadHiddenTx,
        openTab,
        link,
        query,
        setQuery,
        sort,
        setSort,
        catFilter,
        setCatFilter,
        linkedRows,
        linkFailed,
        loadingLink,
        collection,
        setDateRange,
        dateRange,
        cardFilter,
        setCardFilter,
        currencyFilter,
        setCurrencyFilter,
        visible,
        columns,
        changeColumns,
        acctFilter,
        setAcctFilter,
        showHidden,
        setShowHidden,
        showTransfers,
        setShowTransfers,
        amountRange,
        setAmountRange,
        setLoadingHidden,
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
        acctOptions,
        catOptions,
    } = controls;
    const queryResult = useTransactionQuery(controls);
    const {
        addedFilters,
        setAddedFilters,
        sql,
        local,
        partial,
        native,
        view,
        currencyOf,
        metadata,
        filtered,
        transferCount,
        hiddenCount,
        amountBounds,
        total,
        items,
    } = queryResult;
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

    // Fixed-position overlays must not live under .fade-in: its transform
    // animation reparents their containing block for 250ms and snaps them to
    // the viewport when it finishes (a countable layout shift on /transactions).
    const buildFilterCatalog = () => {
        const filterCatalog = [
            {
                name: "Hide",
                icon: EyeSlash,
                active: !showHidden || !showTransfers,
                clear: () => {
                    if (!showHidden) setLoadingHidden(true);
                    resetScroll(setShowHidden)(true);
                    setShowTransfers(true);
                },
                control: (
                    <Popover
                        position="bottom-start"
                        trapFocus
                        width={158}
                        onOpen={() => {
                            void loadHiddenTx();
                        }}
                    >
                        <Popover.Target>
                            <Button
                                variant="default"
                                leftSection={<EyeSlash width={14} height={14} />}
                            >
                                Hide
                            </Button>
                        </Popover.Target>
                        <Popover.Dropdown className="glass" p={4}>
                            {[
                                {
                                    label: "Transfers",
                                    count: transferCount,
                                    shown: showTransfers,
                                    otherShown: showHidden,
                                    setShown: setShowTransfers,
                                },
                                {
                                    label: "Hidden",
                                    count: hiddenTx == null ? "…" : hiddenCount,
                                    shown: showHidden,
                                    otherShown: showTransfers,
                                    setShown: setShowHidden,
                                },
                            ].map(({ label, count, shown, otherShown, setShown }) => (
                                <UnstyledButton
                                    key={label}
                                    className="tx-visibility-option"
                                    role="checkbox"
                                    aria-checked={!shown}
                                    onClick={() => {
                                        resetScroll(setShown)(!shown);
                                        if (!shown && otherShown)
                                            setAddedFilters((names) =>
                                                names.filter((name) => name !== "Hide"),
                                            );
                                    }}
                                >
                                    <span>
                                        {!shown && <Check width={14} height={14} aria-hidden />}
                                    </span>
                                    {label} ({count})
                                </UnstyledButton>
                            ))}
                        </Popover.Dropdown>
                    </Popover>
                ),
            },
            {
                name: "Category",
                icon: Tags,
                active: catFilter.length > 0,
                clear: () => resetScroll(setCatFilter)([]),
                control: (
                    <InlineSelect
                        multiple
                        resetValue="all"
                        leftSection={<Tags width={14} height={14} aria-hidden />}
                        value={catFilter}
                        onChange={resetScroll(setCatFilter)}
                        data={[
                            { value: "all", label: "All categories" },
                            { value: "none", label: "Uncategorized" },
                            ...catOptions,
                        ]}
                        searchable
                    />
                ),
            },
            {
                name: "Date",
                icon: Calendar,
                active: dateRange !== null,
                clear: () => resetScroll(setDateRange)(null),
                control: (
                    <TransactionDateFilter
                        value={dateRange}
                        onChange={resetScroll(setDateRange)}
                        latestDate={metadata.latestDate}
                    />
                ),
            },
            {
                name: "Account",
                icon: Wallet,
                active: acctFilter.length > 0,
                clear: () => resetScroll(setAcctFilter)([]),
                control: (
                    <InlineSelect
                        multiple
                        resetValue="all"
                        leftSection={<Wallet width={14} height={14} aria-hidden />}
                        value={acctFilter}
                        onChange={resetScroll(setAcctFilter)}
                        data={[
                            { value: "all", label: "All accounts" },
                            ...acctOptions,
                            ...acctFilter
                                .filter((id) => !acctOptions.some((option) => option.value === id))
                                .map((value) => ({
                                    value,
                                    label: acctName.get(Number(value)) ?? `Account #${value}`,
                                })),
                        ]}
                    />
                ),
            },
            {
                name: "Amount",
                icon: Calculator,
                active: amountRange.some((n) => n !== null),
                clear: () => resetScroll(setAmountRange)([null, null]),
                control: (
                    <TransactionAmountFilter
                        bounds={amountBounds}
                        range={amountRange}
                        onRangeChange={resetScroll(setAmountRange)}
                        count={view?.count ?? filtered.length}
                        total={total}
                    />
                ),
            },
            {
                name: "Card",
                icon: CreditCard,
                active: cardFilter.length > 0,
                clear: () => resetScroll(setCardFilter)([]),
                control: (
                    <InlineSelect
                        multiple
                        resetValue="all"
                        leftSection={<CreditCard width={14} height={14} aria-hidden />}
                        value={cardFilter}
                        onChange={resetScroll(setCardFilter)}
                        searchable
                        data={[{ value: "all", label: "All cards" }, ...metadata.cards]}
                    />
                ),
            },
            {
                name: "Currency",
                icon: CircleDollar,
                active: currencyFilter.length > 0,
                clear: () => resetScroll(setCurrencyFilter)([]),
                control: (
                    <InlineSelect
                        multiple
                        resetValue="all"
                        leftSection={<CircleDollar width={14} height={14} aria-hidden />}
                        value={currencyFilter}
                        onChange={resetScroll(setCurrencyFilter)}
                        searchable
                        data={[{ value: "all", label: "All currencies" }, ...metadata.currencies]}
                    />
                ),
            },
            {
                name: "SQL",
                icon: Database,
                active: Boolean(sql),
                clear: () => useStore.setState({ sqlFilter: null }),
                control: (
                    <Button
                        variant={sql ? "light" : "default"}
                        leftSection={<Database width={14} height={14} aria-hidden />}
                        aria-pressed={Boolean(sql)}
                        onClick={() => openTab("transaction-sql", {}, "transaction-sql")}
                    >
                        SQL{sql ? ` · ${sql.ids.size}` : ""}
                    </Button>
                ),
            },
        ].filter((item) => item.name !== "Account" || activeAccounts.length > 1 || item.active);
        return { filterCatalog };
    };
    const { filterCatalog } = buildFilterCatalog();
    const visibleFilters = [
        ...new Set([...addedFilters, ...filterCatalog.filter((f) => f.active).map((f) => f.name)]),
    ];
    const availableFilters = filterCatalog.filter((f) => !visibleFilters.includes(f.name));
    const filterRow = useRef<HTMLDivElement>(null);
    const openAddedFilter = useRef(false);
    useEffect(() => {
        if (!openAddedFilter.current) return;
        openAddedFilter.current = false;
        // New chips are prepended. Use their regular trigger so each editor initializes normally.
        const trigger =
            filterRow.current?.querySelector<HTMLButtonElement>(".tx-filter-chip button");
        const frame = requestAnimationFrame(() => {
            trigger?.focus({ preventScroll: true });
            trigger?.click();
        });
        return () => cancelAnimationFrame(frame);
    }, [addedFilters]);
    const renderAddFilter = () =>
        availableFilters.length > 0 && (
            <Menu position="bottom-start" width={210} shadow="md">
                <Menu.Target>
                    <Button
                        variant="subtle"
                        className="tx-filter-add"
                        aria-label="Add filter"
                        leftSection={<Plus width={16} height={16} />}
                    >
                        Add filter
                    </Button>
                </Menu.Target>
                <Menu.Dropdown>
                    <Menu.Label>Transaction filters</Menu.Label>
                    {availableFilters.map(({ name, icon: Icon }) => (
                        <Menu.Item
                            key={name}
                            leftSection={<Icon width={16} height={16} />}
                            onClick={() => {
                                if (filterRow.current) filterRow.current.scrollLeft = 0;
                                openAddedFilter.current = true;
                                setAddedFilters([name, ...visibleFilters]);
                            }}
                        >
                            {name}
                        </Menu.Item>
                    ))}
                </Menu.Dropdown>
            </Menu>
        );

    const renderTransactionCount = () => (
        <>
            <TransactionCount
                count={view?.count ?? filtered.length}
                rows={
                    partial?.loaded ??
                    (native ? snapshot.transactionsTotal! : snapshot.transactions.length)
                }
                progress={txProgress}
                live={link !== null}
                message={
                    linkFailed ? "Link unavailable" : loadingLink ? "Loading selection…" : null
                }
            >
                {linkedRows && collection && linkedRows.ids.size < linkedRows.size && (
                    <span>· {linkedRows.size - linkedRows.ids.size} unavailable</span>
                )}
                {showHidden && hiddenCount > 0 && <span>· {hiddenCount} hidden</span>}
            </TransactionCount>
        </>
    );
    const renderToolbar = () => (
        <>
            <div className="budget-toolbar tx-toolbar">
                <h1 className="page-title" style={{ margin: 0 }}>
                    Transactions
                </h1>
                {renderTransactionCount()}
                <div className="tx-actions">
                    <FTextInput
                        value={query}
                        onChange={(e) => resetScroll(setQuery)(e.target.value)}
                        placeholder="Search description or comment"
                        className="tx-search"
                        label={<Magnifier width={14} height={14} />}
                        aria-label="Search description or comment"
                        rightSectionPointerEvents="all"
                        rightSection={
                            query ? (
                                <CloseButton
                                    size="sm"
                                    aria-label="Clear search"
                                    onClick={() => resetScroll(setQuery)("")}
                                />
                            ) : null
                        }
                    />
                </div>
                <InlineSelect
                    multiple
                    searchable={false}
                    data={allLabels.map((label) => ({
                        label,
                        value: label,
                        disabled: visible.length === 1 && visible.includes(label),
                    }))}
                    value={visible}
                    onChange={changeColumns}
                    className="tx-columns"
                    iconTrigger={{
                        label: "Choose columns",
                        icon: (
                            <>
                                <Gear width={17} height={17} aria-hidden />
                                {visible.length < allLabels.length && (
                                    <span className="tx-columns-dot" aria-hidden />
                                )}
                            </>
                        ),
                    }}
                />
                <div className="tx-filter-bar">
                    {renderAddFilter()}
                    <div className="tx-filters" ref={filterRow}>
                        {visibleFilters.map((name) => {
                            const filter = filterCatalog.find((f) => f.name === name);
                            if (!filter) return null;
                            return (
                                <div className="tx-filter-chip" key={name}>
                                    {filter.control}
                                    <CloseButton
                                        size="xs"
                                        aria-label={`Remove ${name} filter`}
                                        onClick={() => {
                                            filter.clear();
                                            setAddedFilters(
                                                visibleFilters.filter((key) => key !== name),
                                            );
                                        }}
                                    />
                                </div>
                            );
                        })}
                        {(collection || linkFailed) && (
                            <Tooltip
                                label={
                                    linkFailed
                                        ? "Return to the full transaction list."
                                        : "Only transactions from this link are shown. Select Show all to return to the full transaction list."
                                }
                                openDelay={700}
                                position="bottom"
                                multiline
                                w={250}
                            >
                                <Button
                                    component="a"
                                    href="/transactions"
                                    aria-description="Return to the full transaction list"
                                    variant="default"
                                    leftSection={<Link width={14} height={14} aria-hidden />}
                                >
                                    Show all
                                </Button>
                            </Tooltip>
                        )}
                    </div>
                </div>
            </div>
        </>
    );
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
