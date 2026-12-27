import TransactionCount from "../../components/TransactionCount.jsx";
import { allLabels } from "../../components/transactionColumns.js";
import type { Dispatch, SetStateAction } from "react";
import { Button, CloseButton, Tooltip } from "@mantine/core";
import { FTextInput } from "../../ui/fields.jsx";
import InlineSelect from "../../ui/InlineSelect.jsx";
import { Link, Gear, Magnifier } from "@gravity-ui/icons";
import "../budget.css";
import "../transfers.css";

import type { ControlsModel } from "./useTransactionControls.js";
import type { QueryResultModel } from "./useTransactionQuery.js";
import type { FiltersModel } from "./useTransactionFilters.jsx";
export function transactionToolbar(
    resetScroll: <T>(fn: Dispatch<SetStateAction<T>>) => (value: T) => void,
    controls: ControlsModel,
    queryResult: QueryResultModel,
    filters: FiltersModel,
) {
    const {
        snapshot,
        txProgress,
        link,
        query,
        setQuery,
        linkedRows,
        linkFailed,
        loadingLink,
        collection,
        visible,
        changeColumns,
        showHidden,
    } = controls;
    const { setAddedFilters, partial, native, view, filtered, hiddenCount } = queryResult;
    const { filterCatalog, visibleFilters, filterRow, renderAddFilter } = filters;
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
    return { renderToolbar };
}
