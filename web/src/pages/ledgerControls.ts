import { useEffect } from "react";
import type { LedgerSort } from "../engine/transfers.js";
import type { DateRange } from "../components/TransactionDateFilter.jsx";
import type { AmountRange } from "../components/TransactionAmountFilter.jsx";
export function useLedgerUrl({
    query,
    link,
    linkedEntry,
    linkedId,
    customRange,
    amountRange,
    showHidden,
    showTransfers,
    sort,
    catFilter,
    acctFilter,
    cardFilter,
    currencyFilter,
}: {
    query: string;
    link: string | null;
    linkedEntry: boolean;
    linkedId: string;
    customRange: DateRange | undefined;
    amountRange: AmountRange;
    showHidden: boolean;
    showTransfers: boolean;
    sort: LedgerSort;
    catFilter: string[];
    acctFilter: string[];
    cardFilter: string[];
    currencyFilter: string[];
}) {
    useEffect(() => {
        const url = new URL(window.location.href);
        const p = url.searchParams;
        const keepLink = linkedEntry && query === `#${linkedId}`;
        if (keepLink) p.set("transactionId", linkedId);
        else p.delete("transactionId");
        if (customRange !== undefined) p.delete("transferPair");
        const queryParams = () => ({
            q: keepLink ? null : query || null,
            from: customRange?.[0],
            to: customRange?.[1],
            minKop: amountRange[0],
            maxKop: amountRange[1],
            hidden: showHidden === (keepLink || link !== null) ? null : Number(showHidden),
            transfers: showTransfers === (keepLink || link !== null) ? null : Number(showTransfers),
            sort: sort?.column,
            direction: sort?.direction,
        });
        for (const [key, value] of Object.entries(queryParams())) {
            if (value == null) p.delete(key);
            else p.set(key, String(value));
        }
        p.delete("category");
        p.delete("account");
        p.delete("card");
        p.delete("currency");
        appendFilters(p, {
            card: cardFilter,
            currency: currencyFilter,
            category: catFilter,
            account: acctFilter,
        });
        // Keep the router entry and input focus while typing or dragging.
        if (url.href !== window.location.href)
            window.history.replaceState(window.history.state, "", url);
    }, [
        query,
        link,
        linkedEntry,
        linkedId,
        customRange,
        amountRange,
        showHidden,
        showTransfers,
        sort,
        catFilter,
        acctFilter,
        cardFilter,
        currencyFilter,
    ]);
}
import { type EffectiveTransaction } from "../engine/splits.js";
import type { Transaction } from "../types.js";

export function rowTransactionId(t: Transaction | EffectiveTransaction) {
    return typeof t.id === "number" ? t.id : "parentId" in t ? t.parentId : undefined;
}
export function needsExpansion(id: string | null | undefined, expanded: Set<string>): id is string {
    return id != null && !expanded.has(id);
}
export function selectAllShortcut(event: KeyboardEvent) {
    return !(
        !(event.ctrlKey || event.metaKey) ||
        event.altKey ||
        event.shiftKey ||
        (event.code !== "KeyA" && event.key.toLowerCase() !== "a") ||
        !ledgerShortcut(event)
    );
}
export function ledgerShortcut(event: Event) {
    if (
        event.defaultPrevented ||
        document.querySelector('[role="dialog"], [role="alertdialog"], dialog[open]')
    )
        return false;
    const target = event.target;
    return !(
        target instanceof HTMLElement &&
        (target.isContentEditable ||
            target.closest(
                'input:not([type="checkbox"]), textarea, select, [role="textbox"], [contenteditable="true"]',
            ))
    );
}

function appendFilters(params: URLSearchParams, filters: Record<string, string[]>) {
    for (const [key, values] of Object.entries(filters))
        for (const value of values) params.append(key, value);
}
export const transactionAmount = new Intl.NumberFormat("ru-RU", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
});

export function transactionMoney(kop: number): string {
    return `${transactionAmount.format(kop / 100)} ₽`;
}
