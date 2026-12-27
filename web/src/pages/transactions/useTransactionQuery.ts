import { localTables } from "../../engine/localTable.js";
import { facets, ledgerTable } from "../../engine/ledgerTable.js";
import { peekSeed, ledgers, nativeSnapshots, partialSnapshots } from "../../engine/ledger.js";
import { reserveRefunds } from "../../engine/refunds.js";
import { useEffect, useMemo, useRef, useState } from "react";
import { useStore } from "../../store.js";
import { mergeTransactions } from "../../mergeTransactions.js";
import { mergeTransferRows, type TransferTableItem } from "../../engine/transfers.js";
import { splitPartTransaction, type EffectiveTransaction } from "../../engine/splits.js";
import "../budget.css";
import "../transfers.css";
import type { Transaction } from "../../types.js";

import type { ControlsModel } from "./useTransactionControls.js";
interface SplitTableItem {
    kind: "split";
    key: string;
    tx: EffectiveTransaction;
}
type LedgerItem = TransferTableItem | SplitTableItem;

export function useTransactionQuery(controls: ControlsModel) {
    const {
        snapshot,
        hiddenTx,
        link,
        query,
        sort,
        catFilter,
        linkedRows,
        collection,
        dateRange,
        cardFilter,
        currencyFilter,
        acctFilter,
        showHidden,
        showTransfers,
        amountRange,
        selection,
        setSelected,
        expanded,
        accounts,
        acctById,
    } = controls;
    const [addedFilters, setAddedFilters] = useState<string[]>([]);
    const sql = useStore((s) => s.sqlFilter);
    const previousSql = useRef(sql);
    useEffect(() => {
        if (previousSql.current !== sql) {
            if (!sql) setAddedFilters((names) => names.filter((name) => name !== "SQL"));
            previousSql.current = sql;
            window.scrollTo({ top: 0 });
            setSelected(new Set());
        }
    }, [sql, setSelected]);
    const local = localTables.get(snapshot);
    local?.waitForRecovery();
    if (
        local &&
        [
            sql,
            query !== "",
            link !== null,
            dateRange,
            sort,
            acctFilter.length,
            catFilter.length,
            cardFilter.length,
            currencyFilter.length,
            amountRange.some((n) => n !== null),
            showTransfers,
            showHidden,
            expanded.size,
            selection.size,
        ].some(Boolean)
    )
        throw local.resume();
    const partial = partialSnapshots.get(snapshot);
    const source = useMemo(() => {
        const ledger = local ? peekSeed(snapshot.transactions) : nativeSnapshots.get(snapshot);
        return partial ?? (ledger ? { ledger } : undefined);
    }, [partial, snapshot, local]);
    const indexedSource = () => {
        const indexed = [...catFilter, ...acctFilter].every(
            (id) =>
                id === "none" || (Number.isSafeInteger(Number(id)) && String(Number(id)) === id),
        )
            ? source
            : undefined;
        const native = sql ? undefined : indexed;
        return native;
    };
    const native = indexedSource();
    const info = useMemo(
        () => (native ? facets.parse(local ? local.header.facets : native.ledger.facets()) : null),
        [native, local],
    );
    const combined = useMemo(
        () =>
            native ? (hiddenTx ?? []) : mergeTransactions(snapshot.transactions, hiddenTx ?? []),
        [native, snapshot, hiddenTx],
    );
    const view = useMemo(
        () =>
            native
                ? ledgerTable(
                      native.ledger,
                      {
                          filter: {
                              query,
                              ids:
                                  link !== null && linkedRows?.size !== 1
                                      ? [...(linkedRows?.ids ?? [])]
                                      : null,
                              dates: dateRange,
                              accounts: acctFilter.map(Number),
                              cards: cardFilter,
                              currencies: currencyFilter,
                              accountCurrencies: accounts.map((a) => [a.id, a.currency]),
                              categories: catFilter.filter((id) => id !== "none").map(Number),
                              uncategorized: catFilter.includes("none"),
                          },
                          range: amountRange,
                          transfers: showTransfers,
                          showHidden,
                          hidden: combined,
                          expanded: [...expanded],
                          sort,
                      },
                      combined,
                      local,
                  )
                : null,
        [
            native,
            local,
            link,
            linkedRows,
            showHidden,
            combined,
            query,
            dateRange,
            acctFilter,
            cardFilter,
            currencyFilter,
            accounts,
            catFilter,
            amountRange,
            showTransfers,
            expanded,
            sort,
        ],
    );
    const currencyOf = useMemo(
        () => (t: Pick<Transaction, "currency" | "accountId">) =>
            (t.currency ?? "") || (acctById.get(t.accountId)?.currency ?? ""),
        [acctById],
    );
    const metadata = useMemo(() => {
        const cards = new Set(cardFilter);
        const currencies = new Set(currencyFilter);
        let latestDate: string | undefined = (local?.header.bounds ?? native?.ledger.bounds())
            ?.at(-1)
            ?.slice(0, 10);
        const collectFacets = () => {
            if (info) {
                for (const card of info.cards) cards.add(card);
                for (const code of info.currencies) currencies.add(code);
                for (const id of info.accounts) {
                    const code = acctById.get(id)?.currency;
                    if (code != null && code !== "") currencies.add(code);
                }
            }
        };
        collectFacets();
        for (const row of combined) {
            const date = row.date.slice(0, 10);
            if (latestDate === undefined || date > latestDate) latestDate = date;
            if (row.card != null && row.card !== "") cards.add(row.card);
            const currency = currencyOf(row);
            if (currency) currencies.add(currency);
        }
        return { cards: [...cards].sort(), currencies: [...currencies].sort(), latestDate };
    }, [combined, currencyOf, cardFilter, currencyFilter, native, local, info, acctById]);

    const refundTotals = useMemo(
        () => reserveRefunds(info ? [...info.refunds, ...combined] : combined, []).totals,
        [combined, info],
    );

    const sqlRows = useMemo(
        () => (sql ? combined.filter((t) => sql.ids.has(t.id)) : combined),
        [combined, sql],
    );
    const amountSourceRows = useMemo(() => {
        const q = query.trim().toLowerCase();
        const ledger =
            link === null &&
            [...catFilter, ...acctFilter].every(
                (id) =>
                    id === "none" ||
                    (Number.isSafeInteger(Number(id)) && String(Number(id)) === id),
            )
                ? ledgers.get(sqlRows)
                : undefined;
        if (ledger) {
            const hits = ledger.select({
                query: q,
                dates: dateRange,
                accounts: acctFilter.map(Number),
                cards: cardFilter,
                currencies: currencyFilter,
                accountCurrencies: accounts.map((a) => [a.id, a.currency]),
                categories: catFilter.filter((id) => id !== "none").map(Number),
                uncategorized: catFilter.includes("none"),
            });
            return Array.from(hits, (i) => sqlRows[i]!);
        }
        const filterLedger = () => {
            let rows =
                link !== null && linkedRows?.size !== 1
                    ? sqlRows.filter((t) => linkedRows?.ids.has(t.id) === true)
                    : sqlRows;
            if (dateRange !== null) {
                rows = rows.filter((t) => {
                    const date = t.date.slice(0, 10);
                    return date >= dateRange[0] && date <= dateRange[1];
                });
            }
            if (acctFilter.length) {
                const ids = new Set(acctFilter.map(Number));
                rows = rows.filter((t) => ids.has(t.accountId));
            }
            if (cardFilter.length) rows = rows.filter((t) => cardFilter.includes(t.card ?? ""));
            if (currencyFilter.length)
                rows = rows.filter((t) => currencyFilter.includes(currencyOf(t)));
            if (catFilter.length) {
                const ids = new Set(catFilter);
                rows = rows.filter((t) => {
                    if (t.categoryId == null && (t.splits?.length ?? 0) === 0)
                        return ids.has("none");
                    return (
                        ids.has(String(t.categoryId)) ||
                        (t.splits?.some((part) => ids.has(String(part.categoryId))) ?? false)
                    );
                });
            }
            return rows;
        };
        let rows = filterLedger();
        if (/^#\d+$/.test(q)) return rows.filter((t) => t.id === Number(q.slice(1)));
        if (q !== "")
            rows = rows.filter(
                (t) =>
                    t.description.toLowerCase().includes(q) ||
                    t.bankCategory.toLowerCase().includes(q) ||
                    t.comment.toLowerCase().includes(q) ||
                    (t.splits?.some((part) => part.comment.toLowerCase().includes(q)) ?? false),
            );
        return [...rows].reverse(); // newest first
    }, [
        link,
        linkedRows,
        sqlRows,
        accounts,
        query,
        catFilter,
        dateRange,
        acctFilter,
        cardFilter,
        currencyFilter,
        currencyOf,
    ]);

    // signed, not absolute: income and expenses live on opposite sides of zero,
    // and a range that ignores the sign cannot tell "-500 ₽" from "+500 ₽"
    const { filtered, transferCount, hiddenCount, amountBounds, total } = useMemo(() => {
        if (view) return { ...view, filtered: [] };
        const transfers = new Set<string>();
        let hiddenCount = 0;
        let total = 0;
        let min = Infinity;
        let max = -Infinity;
        const included = (t: Transaction) =>
            (showHidden || t.hidden !== true) && (showTransfers || t.transferId == null);
        const filtered = amountSourceRows.filter((t) => {
            const visible = included(t);
            if (visible) {
                total++;
                min = Math.min(min, t.amount);
                max = Math.max(max, t.amount);
            }
            if (
                (amountRange[0] !== null && t.amount < amountRange[0]) ||
                (amountRange[1] !== null && t.amount > amountRange[1])
            )
                return false;
            if (t.transferId != null) transfers.add(t.transferId);
            if (t.hidden === true) hiddenCount++;
            return visible;
        });
        const amountBounds: [number, number] | null = total ? [min, max] : null;
        return { filtered, transferCount: transfers.size, hiddenCount, amountBounds, total };
    }, [amountSourceRows, amountRange, showHidden, showTransfers, view]);

    // the two legs of a transfer are one row here; every item is still exactly
    // one row tall, so the windowing math below stays on a fixed row height
    const items = useMemo<LedgerItem[]>(() => {
        if (view) return [];
        const merged = mergeTransferRows(
            filtered,
            // Never pull an unlinked partner into an exact collection.
            collection ? filtered : sql ? sqlRows : snapshot.transactions,
            expanded,
            sort,
        );
        const result: LedgerItem[] = [];
        for (const item of merged) {
            result.push(item);
            if (
                item.kind !== "tx" ||
                item.tx.splits == null ||
                item.tx.splits.length === 0 ||
                !expanded.has(`s${item.tx.id}`)
            )
                continue;
            result.push(
                ...item.tx.splits.map((part): SplitTableItem => ({
                    kind: "split",
                    key: `s${part.id}`,
                    tx: splitPartTransaction(item.tx, part),
                })),
            );
        }
        return result;
    }, [collection, filtered, snapshot, expanded, sort, view, sql, sqlRows]);

    return {
        addedFilters,
        setAddedFilters,
        sql,
        local,
        partial,
        native,
        combined,
        view,
        currencyOf,
        metadata,
        refundTotals,
        filtered,
        transferCount,
        hiddenCount,
        amountBounds,
        total,
        items,
    };
}
export type QueryResultModel = ReturnType<typeof useTransactionQuery>;
