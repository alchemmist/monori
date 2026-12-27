import { useEffect, useRef } from "react";
import type { Dispatch, SetStateAction } from "react";
import { Button, Menu, Popover, UnstyledButton } from "@mantine/core";
import InlineSelect from "../../ui/InlineSelect.jsx";
import {
    Calendar,
    Wallet,
    Tags,
    CreditCard,
    CircleDollar,
    Calculator,
    Check,
    Database,
    EyeSlash,
    Plus,
} from "@gravity-ui/icons";
import { useStore } from "../../store.js";
import TransactionAmountFilter from "../../components/TransactionAmountFilter.jsx";
import TransactionDateFilter from "../../components/TransactionDateFilter.jsx";
import "../budget.css";
import "../transfers.css";

import type { ControlsModel } from "./useTransactionControls.js";
import type { QueryResultModel } from "./useTransactionQuery.js";
export function useTransactionFilters(
    resetScroll: <T>(fn: Dispatch<SetStateAction<T>>) => (value: T) => void,
    controls: ControlsModel,
    queryResult: QueryResultModel,
) {
    const {
        hiddenTx,
        loadHiddenTx,
        openTab,
        catFilter,
        setCatFilter,
        setDateRange,
        dateRange,
        cardFilter,
        setCardFilter,
        currencyFilter,
        setCurrencyFilter,
        acctFilter,
        setAcctFilter,
        showHidden,
        setShowHidden,
        showTransfers,
        setShowTransfers,
        amountRange,
        setAmountRange,
        setLoadingHidden,
        activeAccounts,
        acctName,
        acctOptions,
        catOptions,
    } = controls;
    const {
        addedFilters,
        setAddedFilters,
        sql,
        view,
        metadata,
        filtered,
        transferCount,
        hiddenCount,
        amountBounds,
        total,
    } = queryResult;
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

    return { filterCatalog, visibleFilters, filterRow, renderAddFilter };
}
export type FiltersModel = ReturnType<typeof useTransactionFilters>;
