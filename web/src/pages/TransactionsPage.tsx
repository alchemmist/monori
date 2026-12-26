import TransactionCount from "../components/TransactionCount.jsx";
import { localTables } from "../engine/localTable.js";
import { facets, ledgerTable } from "../engine/ledgerTable.js";
import {
    peekSeed,
    ledgers,
    nativeSnapshots,
    partialSnapshots,
    transactionDate,
} from "../engine/ledger.js";
import {
    allColumns,
    allLabels,
    loadColumns,
    saveColumns,
    selectionWidth,
} from "../components/transactionColumns.js";
import { SlidersVertical } from "@gravity-ui/icons";
import { reserveRefunds } from "../engine/refunds.js";
import ReceiptDialog from "../components/ReceiptDialog.jsx";
import BankOperationLink from "../components/BankOperationLink.jsx";
import { useTimeout } from "@mantine/hooks";
import MergeTransferDialog from "../components/MergeTransferDialog.jsx";
import TransactionHeader from "../components/TransactionHeader.jsx";
import {
    Suspense,
    useDeferredValue,
    useEffectEvent,
    useEffect,
    useLayoutEffect,
    useMemo,
    useRef,
    useState,
} from "react";
import type { Dispatch, ReactNode, SetStateAction } from "react";
import {
    ActionIcon,
    Button,
    CloseButton,
    Menu,
    Popover,
    Tooltip,
    UnstyledButton,
} from "@mantine/core";
import { FTextInput } from "../ui/fields.jsx";
import EditableCell from "../ui/EditableCell.jsx";
import InlineSelect from "../ui/InlineSelect.jsx";
import AppDialog from "../ui/AppDialog.jsx";
import Tag from "../ui/Tag.jsx";
import {
    Calendar,
    Wallet,
    Tags,
    CreditCard,
    CircleDollar,
    Calculator,
    BranchesRight,
    ChevronDown,
    ChevronRight,
    FileArrowDown,
    ArrowsRotateRight,
    Receipt,
    ArrowRightArrowLeft,
    ArrowUturnCcwLeft,
    Shuffle,
    Link,
    Binoculars,
    LinkSlash,
    Scissors,
    TrashBin,
    Check,
    Database,
    CodeFork,
    CodeMerge,
    ArrowUpToLine,
    Eye,
    EyeSlash,
    Gear,
    Magnifier,
    Plus,
} from "@gravity-ui/icons";
import { api } from "../api.js";
import { isDemo, useBaseCurrency, useStore } from "../store.js";
import { currencySymbol, DEFAULT_CURRENCY } from "../currencies.js";
import { reported } from "../engine/reported.js";
import { orderedGroups, categoriesByGroup } from "../categoryOrder.js";
import { amountInput, fmtDate, parseRub } from "../format.js";
import { useWindowedRows } from "../useWindowedRows.js";
import { useLedgerReloadScroll } from "./useLedgerReloadScroll.js";
import { transactionCsv } from "./transactionCsv.js";
import { useLedgerSelection } from "./useLedgerSelection.js";
import { useLedgerMotion } from "./useLedgerMotion.js";
import { mergeTransactions } from "../mergeTransactions.js";
import TransactionAmountFilter, {
    type AmountRange,
} from "../components/TransactionAmountFilter.jsx";
import TransactionDateFilter, {
    TransactionDateCell,
    type DateRange,
} from "../components/TransactionDateFilter.jsx";
import DeleteTxDialog from "../components/DeleteTxDialog.jsx";
import ConvertTransferDialog from "../components/ConvertTransferDialog.jsx";
import TransferDialog from "../components/TransferDialog.jsx";
import TransferRow from "../components/TransferRow.jsx";
import RefundDialog from "../components/RefundDialog.jsx";
import { mergeTransferRows, type LedgerSort, type TransferTableItem } from "../engine/transfers.js";
import { splitPartTransaction, type EffectiveTransaction } from "../engine/splits.js";
import "./budget.css";
import "./transfers.css";
import type { Id, Transaction } from "../types.js";
import type { SelectOption, SelectSection } from "../ui/InlineSelect.js";

const transactionAmount = new Intl.NumberFormat("ru-RU", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
});

function transactionMoney(kop: number, currency: string): string {
    return `${transactionAmount.format(kop / 100)} ${currencySymbol(currency || DEFAULT_CURRENCY)}`;
}

// td is a fixed 38px + a 1px bottom border; measured for real on mount so zoom
// or font metrics can't let the windowing math drift over thousands of rows
const ROW_H_FALLBACK = 39;

interface SplitTableItem {
    kind: "split";
    key: string;
    tx: EffectiveTransaction;
}
type LedgerItem = TransferTableItem | SplitTableItem;

function ledgerShortcut(event: Event) {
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
    const baseCurrency = useBaseCurrency();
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
    const [query, setQuery] = useState(params.get("q") ?? (linkedEntry ? `#${linkedId}` : ""));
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
    const loadingLink = link !== null && linkedRows === null;
    const collection = linkedRows !== null && linkedRows.size !== 1;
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
    const [showHidden, setShowHidden] = useState(
        params.has("hidden") ? params.get("hidden") === "1" : linkedEntry || link !== null,
    );
    const [showTransfers, setShowTransfers] = useState(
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

    useEffect(() => {
        const url = new URL(window.location.href);
        const p = url.searchParams;
        const keepLink = linkedEntry && query === `#${linkedId}`;
        if (keepLink) p.set("transactionId", linkedId);
        else p.delete("transactionId");
        if (customRange !== undefined) p.delete("transferPair");
        const values = {
            q: keepLink ? null : query || null,
            from: customRange?.[0],
            to: customRange?.[1],
            minKop: amountRange[0],
            maxKop: amountRange[1],
            hidden: showHidden === (keepLink || link !== null) ? null : Number(showHidden),
            transfers: showTransfers === (keepLink || link !== null) ? null : Number(showTransfers),
            sort: sort?.column,
            direction: sort?.direction,
        };
        for (const [key, value] of Object.entries(values)) {
            if (value == null) p.delete(key);
            else p.set(key, String(value));
        }
        p.delete("category");
        p.delete("account");
        p.delete("card");
        p.delete("currency");
        for (const card of cardFilter) p.append("card", card);
        for (const currency of currencyFilter) p.append("currency", currency);
        for (const id of catFilter) p.append("category", id);
        for (const id of acctFilter) p.append("account", id);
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
        const optional = t.transferId == null ? [uncategorized] : [];
        const matches = (groupKind: string | undefined) =>
            groupKind === kind ||
            (t.transferId != null && kind === "expense" && groupKind === "goal");
        const matchingSections = kind
            ? catSections.filter((section) => matches(section.kind))
            : catSections;
        if (!cur || !cur.archived) return [...optional, ...matchingSections];
        const g = groupById.get(cur.groupId);
        const opt = { value: String(cur.id), label: cur.name };
        const clone = matchingSections.map((s) => ({ ...s, options: [...s.options] }));
        if (kind && !matches(g?.kind)) return [...optional, ...clone];
        const sec = clone.find((s) => s.id === cur.groupId);
        if (sec) sec.options.push(opt);
        else
            clone.push({
                id: cur.groupId,
                group: g?.name ?? "Archived",
                ...(g?.kind === undefined ? {} : { kind: g.kind }),
                options: [opt],
            });
        return [...optional, ...clone];
    };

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
    }, [sql]);
    const local = localTables.get(snapshot);
    local?.waitForRecovery();
    if (
        local &&
        (sql ||
            query !== "" ||
            link !== null ||
            dateRange ||
            sort ||
            acctFilter.length ||
            catFilter.length ||
            cardFilter.length ||
            currencyFilter.length ||
            amountRange.some((n) => n !== null) ||
            showTransfers ||
            showHidden ||
            expanded.size ||
            selection.size)
    )
        throw local.resume();
    const partial = partialSnapshots.get(snapshot);
    const source = useMemo(() => {
        const ledger = local ? peekSeed(snapshot.transactions) : nativeSnapshots.get(snapshot);
        return partial ?? (ledger ? { ledger } : undefined);
    }, [partial, snapshot, local]);
    const indexed = [...catFilter, ...acctFilter].every(
        (id) => id === "none" || (Number.isSafeInteger(Number(id)) && String(Number(id)) === id),
    )
        ? source
        : undefined;
    const native = sql ? undefined : indexed;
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
        if (info) {
            for (const card of info.cards) cards.add(card);
            for (const code of info.currencies) currencies.add(code);
            for (const id of info.accounts) {
                const code = acctById.get(id)?.currency;
                if (code != null && code !== "") currencies.add(code);
            }
        }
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
                if (t.categoryId == null && (t.splits?.length ?? 0) === 0) return ids.has("none");
                return (
                    ids.has(String(t.categoryId)) ||
                    (t.splits?.some((part) => ids.has(String(part.categoryId))) ?? false)
                );
            });
        }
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
        const filtered = amountSourceRows.filter((t) => {
            const visible =
                (showHidden || t.hidden !== true) && (showTransfers || t.transferId == null);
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
    const outgoing = chosen.find((t) => t.amount < 0);
    const incoming = chosen.find((t) => t.amount > 0);
    const single = selected.size === 1 && chosen[0]?.hidden !== true ? chosen[0] : undefined;
    const hasOtherAccount = (id: Id) => activeAccounts.some((a) => a.id !== id);
    const noRefund = (t: Transaction) => t.refundOfId == null && (t.refundIds?.length ?? 0) === 0;
    const transferEligible = (t: Transaction) =>
        t.hidden !== true &&
        (t.splits?.length ?? 0) === 0 &&
        t.source !== "adjustment" &&
        t.amount !== 0 &&
        noRefund(t);
    const canConvert =
        single !== undefined && transferEligible(single) && hasOtherAccount(single.accountId);
    // The merge dialog can move one leg to another active account.
    const canMerge =
        selected.size === 2 &&
        outgoing !== undefined &&
        incoming !== undefined &&
        chosen.every(transferEligible) &&
        (outgoing.accountId !== incoming.accountId || hasOtherAccount(outgoing.accountId));
    const canSplit =
        transferIds.length === 0 &&
        (bulkSelection?.splittable ??
            chosen.every((t) => t.hidden !== true && Math.abs(t.amount) >= 2 && noRefund(t)));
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
    const restore = chosen.length > 0 && chosen.every((t) => t.hidden === true);
    const hasHidden = chosen.some((t) => t.hidden === true);
    const mixedVisibility = !restore && hasHidden;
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
    if (merging && !canMerge) setMerging(false);

    const [menuId, setMenuId] = useState<Id | string | null>(null);
    if (
        menuId !== null &&
        (selected.size !== 1 || !selected.has(menuId) || bulkBusy || unmerging)
    ) {
        setMenuId(null);
    }
    const { handlers, onCheckboxChange } = useLedgerSelection(
        selectionKeys,
        selected,
        setSelected,
        rowH,
        setMenuId,
    );
    const withMenu = (id: Id | string, checkbox: React.ReactNode) => {
        return (
            <>
                {checkbox}
                {menuId === id && (
                    <Menu
                        opened
                        onClose={() => setMenuId(null)}
                        position="right-start"
                        offset={8}
                        radius="md"
                    >
                        <Menu.Target>
                            <span aria-hidden="true" className="tx-menu-anchor" />
                        </Menu.Target>
                        <Menu.Dropdown
                            className="glass tx-row-menu"
                            aria-label="Selected transaction actions"
                        >
                            {selectionActions(true)}
                        </Menu.Dropdown>
                    </Menu>
                )}
            </>
        );
    };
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
                    if (!selected.size) setMenuId(id);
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

    const pending =
        txProgress !== null ||
        (showHidden && loadingHidden && hiddenTx === null) ||
        (loadingLink && !linkFailed);
    const incomplete =
        (showHidden && hiddenTx === null) ||
        partial !== undefined ||
        (!native && snapshot.transactions.length < (snapshot.transactionsTotal ?? 0));
    const restoring = useLedgerReloadScroll(pending, incomplete);

    const handleSelectionKey = useEffectEvent((event: KeyboardEvent) => {
        if (event.key === "Escape") {
            if (hasSelection && !event.repeat && ledgerShortcut(event)) setSelected(new Set());
            return;
        }
        if (
            !(event.ctrlKey || event.metaKey) ||
            event.altKey ||
            event.shiftKey ||
            (event.code !== "KeyA" && event.key.toLowerCase() !== "a") ||
            !ledgerShortcut(event)
        )
            return;
        event.preventDefault();
        if (event.repeat) return;
        window.getSelection()?.removeAllRanges();
        if (pending || incomplete) {
            notify({ title: "Select all is unavailable until all transactions are loaded" });
            return;
        }
        setSelected(new Set(selectionMembers.keys()));
    });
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
    const partialTransfer =
        expandedLegSelected ||
        (collection &&
            hasSelection &&
            summaryRows.some((t) => t.transferId != null && selected.has(t.id)));
    const summaryAmount = useMemo(
        () =>
            bulkSelection?.amount ??
            (view && !selected.size
                ? view.amount
                : summaryRows.reduce((sum, tx) => sum + reported(tx), 0)),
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
        if (transfer != null && !expanded.has(transfer)) {
            // Wait for the expanded row and its virtual position before jumping.
            setExpanded((prev) => new Set(prev).add(transfer));
            return;
        }
        jumped.current = true;
        setFocusId(id);
        clearFocusLater();
        jumpToLinkedRow(id);
    }, [linkedRows, txProgress, hiddenTx, showHidden, clearFocusLater, combined, view, expanded]);

    useEffect(() => {
        if (jumped.current || !pair || !pairRange || customRange !== undefined) return;
        jumped.current = true;
        jumpToTransaction(pair.out);
    });

    // an ordinary ledger row. `leg` marks one half of an expanded transfer: the
    // same row, indented and muted, so it reads as belonging to the row above
    // Editing a leg of a transfer would desync the pair, and a hidden row lives
    // outside the snapshot the store edits — both stay read-only.
    const isEditable = (t: Transaction | EffectiveTransaction, leg: boolean) =>
        t.transferId == null &&
        t.hidden !== true &&
        !leg &&
        (t.splits == null || t.splits.length === 0);

    const setSplitCategory = async (t: EffectiveTransaction, categoryId: Id) => {
        const parent = snapshot.transactions.find((transaction) => transaction.id === t.parentId);
        if (!parent) return;
        try {
            await replaceTransactionSplits(
                parent.id,
                (parent.splits ?? []).map((part) => ({
                    categoryId: part.id === t.splitId ? categoryId : part.categoryId,
                    amount: part.amount,
                    comment: part.comment,
                })),
            );
        } catch (error) {
            notify({
                title: "Failed to update split category",
                content: String(error),
                theme: "danger",
            });
        }
    };

    const renderTxRow = (
        t: Transaction | EffectiveTransaction,
        index: number,
        leg: boolean,
        splitPart = false,
    ) => {
        const transactionId =
            typeof t.id === "number" ? t.id : "parentId" in t ? t.parentId : undefined;
        if (transactionId == null) return null;
        const currency = currencyOf(t);
        const amount = transactionMoney(t.amount, currency);
        // Historical assignments stay visible without becoming searchable choices.
        const categoryLabel = t.categoryId != null ? catById.get(t.categoryId)?.name : undefined;
        const editable = !splitPart && isEditable(t, leg);
        const splits = t.splits ?? [];
        const splitExpanded = expanded.has(`s${transactionId}`);
        const Chevron = splitExpanded ? ChevronDown : ChevronRight;
        return (
            <tr
                key={leg ? `l${t.id}` : t.id}
                data-transaction-id={transactionId}
                data-transfer-focus={
                    transactionId === focusId ||
                    (customRange === undefined &&
                        (transactionId === pair?.out || transactionId === pair?.incoming)) ||
                    undefined
                }
                className={`cat-row${leg ? " tx-row_leg" : ""}${splitPart ? " tx-row_leg" : ""}${t.hidden === true ? " tx-hidden-row" : ""}`}
            >
                <td className="tx-selection">
                    {leg && !splitPart && t.transferId != null
                        ? legBox(transactionId, t.transferId)
                        : selectionBox(index)}
                </td>
                {visible.includes("Date") && (
                    <td style={{ textAlign: "left" }} className="tx-cell num tx-date">
                        {editable ? (
                            <TransactionDateCell
                                value={t.date.slice(0, 10)}
                                onChange={(date) => {
                                    // Keep the original time when changing only the day.
                                    void updateTransaction(transactionId, {
                                        date: date + t.date.slice(10),
                                    });
                                }}
                            />
                        ) : (
                            fmtDate(t.date)
                        )}
                    </td>
                )}
                {visible.includes("Description") && (
                    <td
                        className="tx-cell"
                        style={{
                            textAlign: "left",
                            maxWidth: 380,
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                        }}
                    >
                        {splits.length > 0 && (
                            <>
                                <button
                                    type="button"
                                    className="tx-transfer__toggle"
                                    aria-expanded={splitExpanded}
                                    aria-label={`split · ${splits.length}`}
                                    title={`${splitExpanded ? "Hide" : "Show"} split parts (${splits.length})`}
                                    onClick={() => toggleSplit(transactionId)}
                                >
                                    <Chevron width={12} height={12} />
                                </button>
                                <BranchesRight
                                    className="tx-transfer__icon"
                                    width={14}
                                    height={14}
                                />
                            </>
                        )}
                        <div className="tx-description">
                            {editable ? (
                                <EditableCell
                                    label="Description"
                                    placeholder="No description"
                                    draft={t.description}
                                    display={t.description}
                                    onCommit={(v) =>
                                        void updateTransaction(transactionId, { description: v })
                                    }
                                />
                            ) : (
                                t.description
                            )}
                            {t.source === "adjustment" && (
                                <Tag theme="warning" style={{ marginLeft: 8 }}>
                                    adjustment
                                </Tag>
                            )}
                            {t.transferId != null && !leg && (
                                <Tag theme="info" style={{ marginLeft: 8 }}>
                                    transfer
                                </Tag>
                            )}
                            {!leg && t.refundOfId != null && (
                                <Button
                                    variant="subtle"
                                    size="compact-xs"
                                    style={{ marginLeft: 8 }}
                                    onClick={() => jumpToTransaction(t.refundOfId!)}
                                >
                                    refund
                                </Button>
                            )}
                            {t.hidden === true && <Tag style={{ marginLeft: 8 }}>hidden</Tag>}
                        </div>
                    </td>
                )}
                {visible.includes("Amount") && (
                    <td className="tx-cell">
                        <span className={`tx-amount money num ${t.amount > 0 ? "money_pos" : ""}`}>
                            {editable ? (
                                <EditableCell
                                    currency
                                    label="Amount"
                                    align="right"
                                    draft={amountInput(t.amount) || "0"}
                                    display={amount}
                                    onCommit={(v) => {
                                        // typed in major units, stored in minor units; the sign is
                                        // part of what you type, so an expense keeps its
                                        // minus and a refund can be flipped to income
                                        if (v === "") return;
                                        const kop = parseRub(v);
                                        if (kop != null && kop !== t.amount)
                                            void updateTransaction(transactionId, { amount: kop });
                                    }}
                                />
                            ) : (
                                amount
                            )}
                        </span>
                        {!leg && t.refundIds != null && t.refundIds.length > 0 && (
                            <Button
                                variant="subtle"
                                size="compact-xs"
                                className="tx-refund-amount"
                                onClick={() => jumpToTransaction(t.refundIds![0]!)}
                            >
                                refunded · {transactionMoney(refundTotals[t.id]!, currency)}
                            </Button>
                        )}
                    </td>
                )}
                {visible.includes("Currency") && <td style={{ textAlign: "left" }}>{currency}</td>}
                {visible.includes("Card") && <td style={{ textAlign: "left" }}>{t.card}</td>}
                {visible.includes("Bank category") && (
                    <td style={{ textAlign: "left", color: "var(--m-text-dim)" }}>
                        {t.bankCategory}
                    </td>
                )}
                {visible.includes("Account") && (
                    <td className="tx-cell" style={{ textAlign: "left" }}>
                        {t.transferId != null || t.hidden === true || splitPart ? (
                            <span style={{ color: "var(--m-text-dim)", paddingLeft: 4 }}>
                                {acctName.get(t.accountId) ?? "—"}
                            </span>
                        ) : (
                            <InlineSelect
                                small
                                borderless
                                value={String(t.accountId)}
                                onChange={(v) => {
                                    if (v !== "") setTxAccount(transactionId, +v);
                                }}
                                data={acctOptionsFor(t)}
                            />
                        )}
                    </td>
                )}
                {visible.includes("Category") && (
                    <td className="tx-cell" style={{ textAlign: "left" }}>
                        {splitPart ? (
                            <InlineSelect
                                small
                                borderless
                                searchable
                                placeholder={categoryLabel ?? "—"}
                                value={t.categoryId != null ? String(t.categoryId) : null}
                                onChange={(value) => {
                                    if (value !== "") void setSplitCategory(t, +value);
                                }}
                                data={catSectionsFor(t)}
                            />
                        ) : (t.transferId != null && t.categoryId == null) ||
                          t.hidden === true ||
                          (t.splits != null && t.splits.length > 0) ? (
                            <span style={{ color: "var(--m-text-faint)", paddingLeft: 4 }}>
                                {t.hidden === true
                                    ? t.categoryId == null
                                        ? "—"
                                        : (catById.get(t.categoryId)?.name ?? "—")
                                    : splits.length > 0
                                      ? "Split"
                                      : "—"}
                            </span>
                        ) : (
                            <InlineSelect
                                small
                                borderless
                                searchable
                                placeholder={categoryLabel ?? "—"}
                                value={t.categoryId != null ? String(t.categoryId) : null}
                                onChange={(v) => setTxCategory(transactionId, v ? +v : null)}
                                data={catSectionsFor(t)}
                            />
                        )}
                    </td>
                )}
                {visible.includes("Comment") && (
                    <td className="tx-cell tx-comment" style={{ textAlign: "left" }}>
                        {editable ? (
                            <EditableCell
                                label="Comment"
                                placeholder="Add a comment"
                                draft={t.comment}
                                display={t.comment}
                                onCommit={(v) =>
                                    void updateTransaction(transactionId, { comment: v })
                                }
                            />
                        ) : (
                            <span style={{ color: "var(--m-text-dim)", paddingLeft: 4 }}>
                                {t.comment}
                            </span>
                        )}
                    </td>
                )}
            </tr>
        );
    };

    // measure a real row once it's on screen so the spacer math matches the DOM
    useLayoutEffect(() => {
        const row = bodyRef.current?.querySelector("tr.cat-row");
        const h = row?.getBoundingClientRect().height;
        if (h != null && h !== 0 && Math.abs(h - rowH) > 0.5) setRowH(h);
    }, [selectionKeys.length, rowH]);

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

    function selectionActions(menu: boolean) {
        const Action = menu ? RowAction : DockAction;
        return (
            <>
                {createRule &&
                    !isDemo() &&
                    chosen.length === selected.size &&
                    chosen.length <= 32 &&
                    chosen.every(
                        (t) => t.description.trim().length > 0 && t.description.length <= 256,
                    ) && (
                        <Action
                            label="Create rule"
                            icon={SlidersVertical}
                            onClick={() => {
                                if (hasHidden) {
                                    notify({
                                        title: "Unhide or deselect hidden transactions before creating a rule",
                                    });
                                    return;
                                }
                                createRule(chosen.map((t) => t.id));
                            }}
                        />
                    )}
                {selected.size === 1 &&
                    summaryRows.map((tx) => (
                        <BankOperationLink
                            key={tx.id}
                            menu={menu}
                            url={tx.bankUrl}
                            account={tx.transferId != null ? acctName.get(tx.accountId) : undefined}
                        />
                    ))}
                {!isDemo() && selected.size === 1 && chosen.length === 1 && (
                    <Action
                        label="FNS receipt"
                        icon={Receipt}
                        onClick={() => setReceiptTx(chosen[0] ?? null)}
                    />
                )}
                {!isDemo() && (
                    <Action
                        label={copied ? "Transaction link copied" : "Copy transaction link"}
                        icon={copied ? Check : Link}
                        onClick={() => void copyLink()}
                    />
                )}
                {!partialTransfer && (
                    <>
                        {transferIds.length === 0 && !mixedVisibility && (
                            <Action
                                label={`${restore ? "Unhide" : "Hide"} transaction${selected.size === 1 ? "" : "s"}`}
                                icon={restore ? Eye : EyeSlash}
                                onClick={changeVisibility}
                            />
                        )}
                        {canSplit && (
                            <Action
                                label={
                                    single
                                        ? (single.splits?.length ?? 0) > 0
                                            ? "Edit split"
                                            : "Split transaction"
                                        : "Split transactions"
                                }
                                tooltip={
                                    single ? undefined : "Open a split tab for each transaction"
                                }
                                icon={Scissors}
                                onClick={() => {
                                    if (
                                        openSplitTabs(bulkSelection?.ids ?? chosen.map((t) => t.id))
                                    )
                                        setSelected(new Set());
                                }}
                            />
                        )}
                        {canConvert && (
                            <Action
                                label="Convert to transfer"
                                tooltip="Create a matching transfer entry"
                                icon={Shuffle}
                                onClick={() => setConverting(single)}
                            />
                        )}
                        {single &&
                            (!isDemo() || (single.splits?.length ?? 0) === 0) &&
                            single.amount > 0 && (
                                <>
                                    <Action
                                        label={
                                            single.refundOfId != null
                                                ? "Change refund link"
                                                : "Mark as refund"
                                        }
                                        icon={ArrowUturnCcwLeft}
                                        onClick={() => setRefunding(single)}
                                    />
                                    {single.refundOfId != null && (
                                        <Action
                                            label="Unlink refund"
                                            icon={LinkSlash}
                                            onClick={() =>
                                                void unlinkRefund(single.id).catch(
                                                    (error: unknown) =>
                                                        notify({
                                                            title: "Failed to unlink refund",
                                                            theme: "danger",
                                                            content: String(error),
                                                        }),
                                                )
                                            }
                                        />
                                    )}
                                </>
                            )}
                        {transferIds.length === selected.size && (
                            <Action
                                label="Unmerge"
                                tooltip="Separate transfers into individual transactions"
                                icon={CodeFork}
                                onClick={() => void unmerge()}
                            />
                        )}
                        {canMerge && (
                            <Action
                                label="Merge as transfer"
                                icon={CodeMerge}
                                onClick={() => setMerging(true)}
                            />
                        )}
                        <Action
                            label={
                                transferIds.length === 1 && selected.size === 1
                                    ? "Delete both transactions"
                                    : selected.size === 1
                                      ? "Delete transaction"
                                      : "Delete transactions"
                            }
                            icon={TrashBin}
                            danger
                            onClick={() => {
                                const legs =
                                    nativeSelection?.filter((t) => t.transferId != null) ??
                                    items.flatMap((item) =>
                                        item.kind === "transfer" && selected.has(item.transferId)
                                            ? [item.out, item.in]
                                            : [],
                                    );
                                setDeleting(bulkSelection?.read() ?? [...chosen, ...legs]);
                            }}
                        />
                    </>
                )}
            </>
        );
    }

    // Fixed-position overlays must not live under .fade-in: its transform
    // animation reparents their containing block for 250ms and snaps them to
    // the viewport when it finishes (a countable layout shift on /transactions).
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
                        <Button variant="default" leftSection={<EyeSlash width={14} height={14} />}>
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
    const addFilter = availableFilters.length > 0 && (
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
                <div className="budget-toolbar tx-toolbar">
                    <h1 className="page-title" style={{ margin: 0 }}>
                        Transactions
                    </h1>
                    <TransactionCount
                        count={view?.count ?? filtered.length}
                        rows={
                            partial?.loaded ??
                            (native ? snapshot.transactionsTotal! : snapshot.transactions.length)
                        }
                        progress={txProgress}
                        live={link !== null}
                        message={
                            linkFailed
                                ? "Link unavailable"
                                : loadingLink
                                  ? "Loading selection…"
                                  : null
                        }
                    >
                        {collection && linkedRows.ids.size < linkedRows.size && (
                            <span>· {linkedRows.size - linkedRows.ids.size} unavailable</span>
                        )}
                        {showHidden && hiddenCount > 0 && <span>· {hiddenCount} hidden</span>}
                    </TransactionCount>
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
                        {addFilter}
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

                <div className="card tx-table">
                    <table
                        className="budget-grid tx-grid ledger-grid"
                        style={{
                            minWidth: columns.reduce(
                                (sum, c) =>
                                    sum +
                                    (columns.length === allColumns.length
                                        ? (c.width ?? 140)
                                        : c.min),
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
                                            hasSelection
                                                ? new Set()
                                                : new Set(selectionMembers.keys()),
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
                {deleting &&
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
                                    <strong>
                                        Both sides of each selected transfer will be deleted.{" "}
                                    </strong>
                                )}
                                This permanently removes the selected transactions and updates your
                                totals. This cannot be undone.
                            </p>
                            {deleting.slice(0, 3).map((t) => (
                                <div key={t.id}>
                                    {fmtDate(t.date)} · {t.description || "No description"} ·{" "}
                                    {transactionMoney(t.amount, currencyOf(t))}
                                </div>
                            ))}
                            {deleting.length > 3 && <div>and {deleting.length - 3} more</div>}
                        </AppDialog>
                    ))}
            </div>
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
            <div className="glass tx-summary" role="group" aria-label="Transaction summary">
                <span>
                    {hasSelection ? "Selected" : pending || incomplete ? "Loaded" : "Count"}{" "}
                    <b>
                        {bulkSelection?.ids.length ??
                            (view && !selected.size ? view.count : summaryRows.length)}
                    </b>
                </span>
                <span>
                    Sum <b>{transactionMoney(summaryAmount, baseCurrency)}</b>
                </span>
            </div>
        </>
    );
}

function TransactionDock({ children }: { children: ReactNode }) {
    const dock = useRef<HTMLDivElement>(null);
    const actions = useRef<HTMLDivElement>(null);

    useLayoutEffect(() => {
        const shell = dock.current!;
        // Measure the natural row independently of the shell's animated width.
        const observer = new ResizeObserver(([entry]) => {
            if (entry) shell.style.width = `${entry.contentRect.width}px`;
        });
        observer.observe(actions.current!);
        return () => observer.disconnect();
    }, []);

    return (
        <div ref={dock} className="glass tx-dock" role="group" aria-label="Transaction actions">
            <div ref={actions} className="tx-dock-actions">
                {children}
            </div>
        </div>
    );
}

function RowAction({ label, icon: Icon, danger, onClick }: Parameters<typeof DockAction>[0]) {
    return (
        <Menu.Item
            leftSection={<Icon width={16} height={16} />}
            style={danger === true ? { color: "var(--m-expense-text)" } : undefined}
            onClick={onClick}
        >
            {label}
        </Menu.Item>
    );
}

function DockAction({
    label,
    icon: Icon,
    tooltip,
    danger = false,
    onClick,
}: {
    label: string;
    icon: typeof Plus;
    tooltip?: string | undefined;
    danger?: boolean;
    onClick: () => void;
}) {
    return (
        <Tooltip
            label={tooltip ?? label}
            multiline
            maw={260}
            position="top"
            offset={8}
            openDelay={160}
            events={{ hover: true, focus: true, touch: true }}
        >
            <ActionIcon
                variant="subtle"
                size={30}
                style={danger ? { color: "var(--m-expense-text)" } : undefined}
                aria-label={label}
                onClick={onClick}
            >
                <Icon width={16} height={16} />
            </ActionIcon>
        </Tooltip>
    );
}
