import { useLedgerUrl } from "../ledgerControls.js";
import { transactionDate } from "../../engine/ledger.js";
import {
    allColumns,
    allLabels,
    loadColumns,
    saveColumns,
} from "../../components/transactionColumns.js";
import { useTimeout } from "@mantine/hooks";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api.js";
import { isDemo, useStore } from "../../store.js";
import { orderedGroups, categoriesByGroup } from "../../categoryOrder.js";
import { type AmountRange } from "../../components/TransactionAmountFilter.jsx";
import { type DateRange } from "../../components/TransactionDateFilter.jsx";
import { type LedgerSort } from "../../engine/transfers.js";
import { type EffectiveTransaction } from "../../engine/splits.js";
import "../budget.css";
import "../transfers.css";
import type { Id, Transaction } from "../../types.js";
import type { SelectOption, SelectSection } from "../../ui/InlineSelect.js";

// td is a fixed 38px + a 1px bottom border; measured for real on mount so zoom
// or font metrics can't let the windowing math drift over thousands of rows
const ROW_H_FALLBACK = 39;

export function useTransactionControls() {
    const snapshot = useStore((s) => s.snapshot);
    const txProgress = useStore((s) => s.txProgress);
    const setTxCategory = useStore((s) => s.setTxCategory);
    const setTxAccount = useStore((s) => s.setTxAccount);
    const replaceTransactionSplits = useStore((s) => s.replaceTransactionSplits);
    const updateTransaction = useStore((s) => s.updateTransaction);
    const hiddenTx = useStore((s) => s.hiddenTx);
    const loadHiddenTx = useStore((s) => s.loadHiddenTx);
    const hideTx = useStore((s) => s.hideTx);
    const unhideTx = useStore((s) => s.unhideTx);
    const splitTransfer = useStore((s) => s.splitTransfer);
    const deleteTransferWithLegs = useStore((s) => s.deleteTransferWithLegs);
    const unlinkRefund = useStore((s) => s.unlinkRefund);
    const openTab = useStore((s) => s.openTab);
    const openSplitTabs = useStore((s) => s.openSplitTabs);
    const bulkTransactions = useStore((s) => s.bulkTransactions);
    const notify = useStore((s) => s.notify);
    if (!snapshot) throw new Error("transactions page requires a loaded snapshot");
    const [params] = useState(() => new URLSearchParams(window.location.search));
    const link = new URLSearchParams(window.location.search).get("selection");
    const linkedId = params.get("transactionId") ?? "";
    const linkedEntry = /^\d+$/.test(linkedId);
    const [query, setQuery] = useState(
        () => params.get("q") ?? (linkedEntry ? `#${linkedId}` : ""),
    );
    const [sort, setSort] = useState<LedgerSort>(() => {
        const column = params.get("sort");
        const direction = params.get("direction");
        return (column === "Date" || column === "Amount") &&
            (direction === "ascending" || direction === "descending")
            ? { column, direction }
            : null;
    });
    const [catFilter, setCatFilter] = useState(() =>
        params.getAll("category").filter((id) => /^(none|\d+)$/.test(id)),
    );
    const [linkedRows, setLinkedRows] = useState<{ ids: Set<number>; size: number } | null>(null);
    const [linkFailed, setLinkFailed] = useState(false);
    const [copied, setCopied] = useState(false);
    const [focusId, setFocusId] = useState<number>();
    const { start: clearFocusLater } = useTimeout(() => setFocusId(undefined), 4500);
    const { start: clearCopyLater, clear: cancelCopyTimer } = useTimeout(
        () => setCopied(false),
        1800,
    );
    const linkState = () => {
        const loadingLink = link !== null && linkedRows === null;
        const collection = linkedRows !== null && linkedRows.size !== 1;
        return { loadingLink, collection };
    };
    const { loadingLink, collection } = linkState();
    useEffect(() => {
        if (link === null) return;
        let active = true;
        if (isDemo() || ![22, 36].includes(link.length)) {
            setLinkFailed(true);
            return;
        }
        void api
            .resolveTransactionLink(link)
            .then(({ ids, size }) => {
                if (active) setLinkedRows({ ids: new Set(ids), size });
            })
            .catch(() => {
                if (active) setLinkFailed(true);
            });
        return () => {
            active = false;
        };
    }, [link]);
    const [pair] = useState(() => {
        const ids = params.get("transferPair");
        if (ids === null || !/^\d+,\d+$/.test(ids)) return null;
        const [out, incoming] = ids.split(",");
        return { out: Number(out), incoming: Number(incoming) };
    });
    // The ledger may still be loading older rows when the tab links here.
    const pairRange = useMemo<DateRange>(() => {
        if (!pair) return null;
        const a = transactionDate(snapshot, String(pair.out))?.slice(0, 10);
        const b = transactionDate(snapshot, String(pair.incoming))?.slice(0, 10);
        return a !== undefined && b !== undefined ? (a < b ? [a, b] : [b, a]) : null;
    }, [pair, snapshot]);
    const [customRange, setDateRange] = useState<DateRange | undefined>(() => {
        const from = params.get("from") ?? "";
        const to = params.get("to") ?? "";
        const valid = (date: string) =>
            /^\d{4}-\d{2}-\d{2}$/.test(date) &&
            Number.isFinite(Date.parse(date)) &&
            new Date(date).toISOString().slice(0, 10) === date;
        return valid(from) && valid(to) && from <= to ? [from, to] : undefined;
    });
    const dateRange = customRange === undefined ? pairRange : customRange;
    const [cardFilter, setCardFilter] = useState(() =>
        params.getAll("card").filter((v) => /^\*\d{4}$/.test(v)),
    );
    const [currencyFilter, setCurrencyFilter] = useState(() =>
        params.getAll("currency").filter((v) => /^[A-Z]{3}$/.test(v)),
    );
    const [visible, setVisible] = useState(loadColumns);
    const columns = useMemo(() => allColumns.filter((c) => visible.includes(c.label)), [visible]);
    const changeColumns = (labels: string[]) => {
        const next = allLabels.filter((label) => labels.includes(label));
        if (!next.length) return;
        if (sort && !labels.includes(sort.column)) setSort(null);
        setVisible(next);
        saveColumns(next);
    };
    const [acctFilter, setAcctFilter] = useState(() =>
        params.getAll("account").filter((id) => /^\d+$/.test(id)),
    );
    const [showHidden, setShowHidden] = useState(() =>
        params.has("hidden") ? params.get("hidden") === "1" : linkedEntry || link !== null,
    );
    const [showTransfers, setShowTransfers] = useState(() =>
        params.has("transfers") ? params.get("transfers") === "1" : linkedEntry || link !== null,
    );
    const [amountRange, setAmountRange] = useState<AmountRange>(() => {
        const bound = (key: string) => {
            const raw = params.get(key);
            return raw !== null && /^-?\d+$/.test(raw) && Number.isSafeInteger(Number(raw))
                ? Number(raw)
                : null;
        };
        const min = bound("minKop");
        const max = bound("maxKop");
        return min !== null && max !== null && min > max ? [null, null] : [min, max];
    });

    const [loadingHidden, setLoadingHidden] = useState(showHidden);
    useEffect(() => {
        if (!loadingHidden) return;
        void Promise.resolve(loadHiddenTx()).finally(() => setLoadingHidden(false));
    }, [loadingHidden, loadHiddenTx]);

    useLedgerUrl({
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
    });
    const [transferring, setTransferring] = useState(false);
    const [selection, setSelected] = useState<Set<Id | string>>(new Set());
    const [unmerging, setUnmerging] = useState(false);
    const [merging, setMerging] = useState(false);
    const [expanded, setExpanded] = useState(() => new Set<string>());
    const [deleting, setDeleting] = useState<Transaction[] | null>(null);
    const [bulkBusy, setBulkBusy] = useState(false);
    const [receiptTx, setReceiptTx] = useState<Transaction | null>(null);
    const [converting, setConverting] = useState<Transaction | null>(null);
    const [refunding, setRefunding] = useState<Transaction | null>(null);
    const bodyRef = useRef<HTMLTableSectionElement>(null);
    const [rowH, setRowH] = useState(ROW_H_FALLBACK);
    const [showTop, setShowTop] = useState(false);

    // the ledger is one long scroll, so once you're a screenful down offer a jump
    // back to the top (rAF-coalesced so the scroll handler stays cheap)
    useEffect(() => {
        let raf = 0;
        const onScroll = () => {
            if (raf) return;
            raf = requestAnimationFrame(() => {
                raf = 0;
                setShowTop(window.scrollY > window.innerHeight);
            });
        };
        onScroll();
        window.addEventListener("scroll", onScroll, { passive: true });
        return () => {
            window.removeEventListener("scroll", onScroll);
            if (raf !== 0) cancelAnimationFrame(raf);
        };
    }, []);

    const accounts = useMemo(() => snapshot.accounts, [snapshot.accounts]);
    const activeAccounts = useMemo(() => accounts.filter((a) => !a.archived), [accounts]);
    const acctById = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);
    const acctName = useMemo(() => new Map(accounts.map((a) => [a.id, a.name])), [accounts]);
    const acctOptions = useMemo(
        () => activeAccounts.map((a) => ({ value: String(a.id), label: a.name })),
        [activeAccounts],
    );

    // Options for moving a row: active accounts plus this row's own account when it
    // is archived, so the current value still renders and you can leave it there.
    const acctOptionsFor = (t: Transaction | EffectiveTransaction): SelectOption[] => {
        const cur = acctById.get(t.accountId);
        if (cur && cur.archived) {
            return [{ value: String(cur.id), label: cur.name }, ...acctOptions];
        }
        return acctOptions;
    };

    // categories in the exact order arranged on the kanban board — groups first
    // (group.sort), then categories within each group (category.sort). `catOptions`
    // is the flat ordered list for the top filter; `catSections` are labelled,
    // group-tinted sections for the per-row picker. Archived ones are dropped here
    // and only re-surfaced by `catSectionsFor` when a row still points at one.
    const { catOptions, catSections } = useMemo(() => {
        const groups = orderedGroups(snapshot.groups);
        const byGroup = categoriesByGroup(snapshot.categories, groups);
        const flat: SelectOption[] = [];
        const sections: SelectSection[] = [];
        for (const g of groups) {
            const opts = (byGroup.get(g.id) ?? [])
                .filter((c) => !c.archived)
                .map((c) => ({ value: String(c.id), label: c.name }));
            flat.push(...opts);
            if (opts.length)
                sections.push({ id: g.id, group: g.name, kind: g.kind, options: opts });
        }
        return { catOptions: flat, catSections: sections };
    }, [snapshot.groups, snapshot.categories]);

    const catById = useMemo(
        () => new Map(snapshot.categories.map((c) => [c.id, c])),
        [snapshot.categories],
    );
    const groupById = useMemo(
        () => new Map(snapshot.groups.map((g) => [g.id, g])),
        [snapshot.groups],
    );

    // like acctOptionsFor: an archived category is missing from the sections, so
    // when this row still points at one, surface it under its own group so the
    // value renders and can be kept or changed.
    const catSectionsFor = (
        t: Transaction | EffectiveTransaction,
    ): Array<SelectOption | SelectSection> => {
        const cur = t.categoryId != null ? catById.get(t.categoryId) : null;
        const uncategorized = { value: "", label: "Leave uncategorized" };
        const linkedRefund = "refundOfId" in t && t.refundOfId != null;
        if (linkedRefund)
            return cur
                ? [{ value: String(cur.id), label: cur.name }]
                : [{ value: "", label: "Uncategorized" }];
        const kind = t.amount < 0 ? "expense" : t.amount > 0 ? "income" : null;
        const matchingSections = kind
            ? catSections.filter((section) => section.kind === kind)
            : catSections;
        if (!cur || !cur.archived) return [uncategorized, ...matchingSections];
        const includeArchived = () => {
            const g = groupById.get(cur.groupId);
            const opt = { value: String(cur.id), label: cur.name };
            const clone = matchingSections.map((s) => ({ ...s, options: [...s.options] }));
            if (kind && g?.kind !== kind) return [uncategorized, ...clone];
            const sec = clone.find((s) => s.id === cur.groupId);
            if (sec) sec.options.push(opt);
            else
                clone.push({
                    id: cur.groupId,
                    group: g?.name ?? "Archived",
                    ...(g?.kind === undefined ? {} : { kind: g.kind }),
                    options: [opt],
                });
            return [uncategorized, ...clone];
        };
        return includeArchived();
    };

    return {
        snapshot,
        txProgress,
        setTxCategory,
        setTxAccount,
        replaceTransactionSplits,
        updateTransaction,
        hiddenTx,
        loadHiddenTx,
        hideTx,
        unhideTx,
        splitTransfer,
        deleteTransferWithLegs,
        unlinkRefund,
        openTab,
        openSplitTabs,
        bulkTransactions,
        notify,
        link,
        query,
        setQuery,
        sort,
        setSort,
        catFilter,
        setCatFilter,
        linkedRows,
        linkFailed,
        copied,
        setCopied,
        focusId,
        setFocusId,
        clearFocusLater,
        clearCopyLater,
        cancelCopyTimer,
        loadingLink,
        collection,
        pair,
        pairRange,
        customRange,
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
        loadingHidden,
        setLoadingHidden,
        transferring,
        setTransferring,
        selection,
        setSelected,
        unmerging,
        setUnmerging,
        merging,
        setMerging,
        expanded,
        setExpanded,
        deleting,
        setDeleting,
        bulkBusy,
        setBulkBusy,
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
        acctById,
        acctName,
        acctOptions,
        acctOptionsFor,
        catOptions,
        catById,
        catSectionsFor,
    };
}
export type ControlsModel = ReturnType<typeof useTransactionControls>;
