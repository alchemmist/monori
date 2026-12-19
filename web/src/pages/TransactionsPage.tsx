import BankOperationLink from "../components/BankOperationLink.jsx";
import { useTimeout } from "@mantine/hooks";
import MergeTransferDialog from "../components/MergeTransferDialog.jsx";
import TransactionHeader from "../components/TransactionHeader.jsx";
import { useEffectEvent, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { ActionIcon, Button, CloseButton, Popover, Tooltip, UnstyledButton } from "@mantine/core";
import { FTextInput } from "../ui/fields.jsx";
import EditableCell from "../ui/EditableCell.jsx";
import InlineSelect from "../ui/InlineSelect.jsx";
import RowMenu from "../ui/RowMenu.jsx";
import Tag from "../ui/Tag.jsx";
import ProgressRing from "../ui/ProgressRing.jsx";
import {
    ArrowDownToLine,
    ArrowRightArrowLeft,
    Link,
    Binoculars,
    Check,
    CodeFork,
    CodeMerge,
    ArrowUpToLine,
    Eye,
    EyeSlash,
    Magnifier,
    Plus,
} from "@gravity-ui/icons";
import { api } from "../api.js";
import { isDemo, useStore } from "../store.js";
import { orderedGroups, categoriesByGroup } from "../categoryOrder.js";
import { amountInput, fmtDate, parseRub } from "../format.js";
import { useWindowedRows } from "../useWindowedRows.js";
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

function transactionMoney(kop: number): string {
    return `${transactionAmount.format(kop / 100)} ₽`;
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

export default function TransactionsPage() {
    const {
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
        notify,
    } = useStore();
    if (!snapshot) throw new Error("transactions page requires a loaded snapshot");
    const link = new URLSearchParams(window.location.search).get("selection");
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
    const linkedId = String(new URLSearchParams(window.location.search).get("transactionId"));
    const [query, setQuery] = useState(/^\d+$/.test(linkedId) ? `#${linkedId}` : "");
    const [sort, setSort] = useState<LedgerSort>(null);
    const [catFilter, setCatFilter] = useState<string[]>([]);
    const [pair] = useState(() => {
        const ids = new URLSearchParams(window.location.search).get("transferPair");
        if (ids === null || !/^\d+,\d+$/.test(ids)) return null;
        const [out, incoming] = ids.split(",");
        return { out: Number(out), incoming: Number(incoming) };
    });
    // The ledger may still be loading older rows when the tab links here.
    const pairRange = useMemo<DateRange>(() => {
        if (!pair) return null;
        const a = snapshot.transactions.find((t) => t.id === pair.out)?.date.slice(0, 10);
        const b = snapshot.transactions.find((t) => t.id === pair.incoming)?.date.slice(0, 10);
        return a !== undefined && b !== undefined ? (a < b ? [a, b] : [b, a]) : null;
    }, [pair, snapshot.transactions]);
    const [customRange, setDateRange] = useState<DateRange>();
    const dateRange = customRange === undefined ? pairRange : customRange;
    const [acctFilter, setAcctFilter] = useState<string[]>([]);
    const [linkedEntry] = useState(query.startsWith("#") || link !== null);
    const [showHidden, setShowHidden] = useState(linkedEntry);
    const [showTransfers, setShowTransfers] = useState(linkedEntry);
    const VisibilityIcon = showHidden && showTransfers ? Eye : EyeSlash;
    const [amountRange, setAmountRange] = useState<AmountRange>([null, null]);

    useEffect(() => {
        // Direct links bypass the Hide popover, which normally refreshes the cache.
        if (linkedEntry) void loadHiddenTx();
    }, [linkedEntry, loadHiddenTx]);
    const [transferring, setTransferring] = useState(false);
    const [selection, setSelected] = useState<Set<Id | string>>(new Set());
    const [unmerging, setUnmerging] = useState(false);
    const [merging, setMerging] = useState(false);
    const [expanded, setExpanded] = useState(() => new Set<string>());
    const [deleting, setDeleting] = useState<Transaction | null>(null);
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

    const combined = useMemo(
        () => mergeTransactions(snapshot.transactions, hiddenTx ?? []),
        [snapshot.transactions, hiddenTx],
    );

    const transactionAmounts = useMemo(
        () => new Map([...snapshot.transactions, ...(hiddenTx ?? [])].map((t) => [t.id, t.amount])),
        [snapshot.transactions, hiddenTx],
    );

    const latestDate = useMemo(
        () =>
            combined
                .map((transaction) => transaction.date.slice(0, 10))
                .sort()
                .at(-1),
        [combined],
    );

    const amountSourceRows = useMemo(() => {
        const q = query.trim().toLowerCase();
        let rows =
            link !== null && linkedRows?.size !== 1
                ? combined.filter((t) => linkedRows?.ids.has(t.id) === true)
                : combined;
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
    }, [link, linkedRows, combined, query, catFilter, dateRange, acctFilter]);

    // signed, not absolute: income and expenses live on opposite sides of zero,
    // and a range that ignores the sign cannot tell "-500 ₽" from "+500 ₽"
    const { filtered, transferCount, hiddenCount, amountBounds, total } = useMemo(() => {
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
    }, [amountSourceRows, amountRange, showHidden, showTransfers]);

    const selectable = useMemo(() => filtered.filter((t) => t.transferId == null), [filtered]);
    // the two legs of a transfer are one row here; every item is still exactly
    // one row tall, so the windowing math below stays on a fixed row height
    const items = useMemo<LedgerItem[]>(() => {
        const merged = mergeTransferRows(filtered, snapshot.transactions, expanded, sort);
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
    }, [filtered, snapshot.transactions, expanded, sort]);

    // Numeric keys select ordinary transactions; string keys select whole pairs.
    const selectionMembers = useMemo(() => {
        const ids = new Map<Id | string, Id[]>();
        for (const t of selectable) ids.set(t.id, [t.id]);
        for (const item of items)
            if (item.kind === "transfer") ids.set(item.transferId, [item.out.id, item.in.id]);
        return ids;
    }, [selectable, items]);
    const selected = useMemo(() => {
        const visible = new Set([...selection].filter((id) => selectionMembers.has(id)));
        return visible.size === selection.size ? selection : visible;
    }, [selection, selectionMembers]);
    if (selected !== selection) setSelected(selected);
    const transferIds = useMemo(
        () => [...selected].filter((id) => typeof id === "string"),
        [selected],
    );
    const chosen = useMemo(
        () => selectable.filter((t) => selected.has(t.id)),
        [selectable, selected],
    );
    const outgoing = chosen.find((t) => t.amount < 0);
    const incoming = chosen.find((t) => t.amount > 0);
    const canMerge =
        selected.size === 2 &&
        Boolean(outgoing && incoming) &&
        chosen.every(
            (t) =>
                t.hidden !== true &&
                (t.splits?.length ?? 0) === 0 &&
                t.source !== "adjustment" &&
                t.refundOfId == null &&
                (t.refundIds?.length ?? 0) === 0,
        );
    const restore = chosen.length > 0 && chosen.every((t) => t.hidden === true);
    const mixedVisibility = !restore && chosen.some((t) => t.hidden === true);
    const visibilityDisabled = mixedVisibility || transferIds.length > 0;
    const changeVisibility = () => {
        const update = restore ? unhideTx : hideTx;
        const failed: string[] = [];
        for (const t of chosen) {
            update(t.id, (error) => {
                failed.push(`#${t.id} ${t.description}`);
                return `Failed (${failed.length}): ${failed.slice(0, 3).join(", ")}. ${String(error)}`;
            });
        }
        setSelected(new Set());
    };
    const copyLink = async () => {
        const ids = [...selected].flatMap((id) => selectionMembers.get(id)!);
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

    const selectionBox = (id: Id | string) => (
        <input
            type="checkbox"
            aria-label={`Select ${typeof id === "string" ? "transfer" : "transaction"} ${id}`}
            checked={selected.has(id)}
            onChange={() => {
                const next = new Set(selected);
                if (!next.delete(id)) next.add(id);
                setSelected(next);
            }}
        />
    );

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
        const index = items.findIndex((item) => item.kind === "tx" && item.tx.id === txId);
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

    const jumpToLinkedRow = useEffectEvent(jumpToTransaction);
    const jumped = useRef(false);
    useEffect(() => {
        if (jumped.current || linkedRows?.size !== 1 || txProgress || hiddenTx === null) return;
        const target = combined.find((t) => linkedRows.ids.has(t.id));
        if (!target) return;
        const { id } = target;
        jumped.current = true;
        setFocusId(id);
        clearFocusLater();
        jumpToLinkedRow(id);
    }, [linkedRows, txProgress, hiddenTx, clearFocusLater, combined]);

    useEffect(() => {
        if (jumped.current || !pair || !pairRange || customRange !== undefined) return;
        jumped.current = true;
        jumpToTransaction(pair.out);
    });

    const runTransferAction =
        (action: (transferId: string) => Promise<void>, title: string) =>
        async (transferId: string) => {
            try {
                await action(transferId);
                notify({ title, theme: "success" });
            } catch (e) {
                notify({
                    title: "Failed to update the transfer",
                    theme: "danger",
                    content: String(e),
                });
            }
        };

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
        leg: boolean,
        splitPart = false,
    ) => {
        const transactionId =
            typeof t.id === "number" ? t.id : "parentId" in t ? t.parentId : undefined;
        if (transactionId == null) return null;
        const amount = transactionMoney(t.amount);
        // Historical assignments stay visible without becoming searchable choices.
        const categoryLabel = t.categoryId != null ? catById.get(t.categoryId)?.name : undefined;
        const editable = !splitPart && isEditable(t, leg);
        const splits = t.splits ?? [];
        const sourceTransaction = snapshot.transactions.find(
            (transaction) => transaction.id === transactionId,
        );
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
                    {!leg && selectionMembers.has(transactionId) && selectionBox(transactionId)}
                </td>
                <td style={{ textAlign: "left" }} className="tx-cell num">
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
                <td
                    className="tx-cell"
                    style={{
                        textAlign: "left",
                        maxWidth: 380,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                    }}
                >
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
                        {splits.length > 0 && (
                            <Button
                                variant="subtle"
                                size="compact-xs"
                                style={{ marginLeft: 8 }}
                                onClick={() => toggleSplit(transactionId)}
                            >
                                split · {splits.length}
                            </Button>
                        )}
                        {t.hidden === true && <Tag style={{ marginLeft: 8 }}>hidden</Tag>}
                    </div>
                </td>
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
                                    // typed in rubles, stored in kopecks; the sign is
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
                            refunded ·{" "}
                            {transactionMoney(
                                t.refundIds.reduce(
                                    (total, id) =>
                                        total +
                                        (transactionAmounts.get(id) ?? t.refundAmounts?.[id] ?? 0),
                                    0,
                                ),
                            )}
                        </Button>
                    )}
                </td>
                <td style={{ textAlign: "left", color: "var(--m-text-dim)" }}>{t.bankCategory}</td>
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
                    ) : t.transferId != null ||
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
                <td className="tx-cell tx-comment" style={{ textAlign: "left" }}>
                    {editable ? (
                        <EditableCell
                            label="Comment"
                            placeholder="Add a comment"
                            draft={t.comment}
                            display={t.comment}
                            onCommit={(v) => void updateTransaction(transactionId, { comment: v })}
                        />
                    ) : (
                        <span style={{ color: "var(--m-text-dim)", paddingLeft: 4 }}>
                            {t.comment}
                        </span>
                    )}
                    {(editable || splits.length > 0) && (
                        <RowMenu
                            className="cat-row__menu"
                            label="Transaction actions"
                            items={[
                                [
                                    ...(t.amount !== 0
                                        ? [
                                              {
                                                  text: splits.length
                                                      ? "Edit split"
                                                      : "Split transaction",
                                                  action: () =>
                                                      openTab(
                                                          "tx-split",
                                                          { transactionId },
                                                          `tx-split-${transactionId}`,
                                                      ),
                                              },
                                          ]
                                        : []),
                                    ...(sourceTransaction &&
                                    !splits.length &&
                                    t.amount !== 0 &&
                                    t.source !== "adjustment" &&
                                    sourceTransaction.refundOfId == null &&
                                    (sourceTransaction.refundIds?.length ?? 0) === 0
                                        ? [
                                              {
                                                  text: "Convert to transfer",
                                                  action: () => setConverting(sourceTransaction),
                                              },
                                          ]
                                        : []),
                                    ...(!splits.length && t.transferId == null && t.amount > 0
                                        ? [
                                              {
                                                  text:
                                                      "refundOfId" in t && t.refundOfId != null
                                                          ? "Change refund link"
                                                          : "Mark as refund",
                                                  action: () =>
                                                      sourceTransaction &&
                                                      setRefunding(sourceTransaction),
                                              },
                                              ...("refundOfId" in t && t.refundOfId != null
                                                  ? [
                                                        {
                                                            text: "Unlink refund",
                                                            action: () => {
                                                                void unlinkRefund(
                                                                    transactionId,
                                                                ).catch((error: unknown) =>
                                                                    notify({
                                                                        title: "Failed to unlink refund",
                                                                        theme: "danger",
                                                                        content: String(error),
                                                                    }),
                                                                );
                                                            },
                                                        },
                                                    ]
                                                  : []),
                                          ]
                                        : []),
                                    {
                                        text: "Hide transaction",
                                        action: () => hideTx(transactionId),
                                    },
                                ],
                                [
                                    {
                                        text: "Delete transaction",
                                        action: () =>
                                            sourceTransaction && setDeleting(sourceTransaction),
                                        theme: "danger",
                                    },
                                ],
                            ]}
                        />
                    )}
                </td>
            </tr>
        );
    };

    // measure a real row once it's on screen so the spacer math matches the DOM
    useLayoutEffect(() => {
        const row = bodyRef.current?.querySelector("tr.cat-row");
        const h = row?.getBoundingClientRect().height;
        if (h != null && h !== 0 && Math.abs(h - rowH) > 0.5) setRowH(h);
    }, [items.length, rowH]);

    const { start, end, padTop, padBottom } = useWindowedRows({
        count: items.length,
        rowHeight: rowH,
        anchorRef: bodyRef,
    });
    useLedgerMotion(bodyRef, items, start, end, rowH);
    const visibleRows = items.slice(start, end);

    // a new filter/search jumps back to the top so you're never left staring at
    // a blank gap where you'd scrolled past the (now shorter) list
    const resetScroll =
        <T,>(fn: Dispatch<SetStateAction<T>>) =>
        (value: T) => {
            window.scrollTo({ top: 0 });
            fn(value);
        };

    return (
        <div className="fade-in tx-ledger">
            <div className="budget-toolbar tx-toolbar">
                <h1 className="page-title" style={{ margin: 0 }}>
                    Transactions
                </h1>
                <div className="tx-filters">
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
                        style={{ width: 260 }}
                    />
                    <InlineSelect
                        multiple
                        resetValue="all"
                        value={catFilter}
                        onChange={resetScroll(setCatFilter)}
                        data={[
                            { value: "all", label: "All categories" },
                            { value: "none", label: "Uncategorized" },
                            ...catOptions,
                        ]}
                        searchable
                    />
                    <TransactionDateFilter
                        value={dateRange}
                        onChange={resetScroll(setDateRange)}
                        latestDate={latestDate}
                    />
                    {activeAccounts.length > 1 && (
                        <InlineSelect
                            multiple
                            resetValue="all"
                            value={acctFilter}
                            onChange={resetScroll(setAcctFilter)}
                            data={[{ value: "all", label: "All accounts" }, ...acctOptions]}
                        />
                    )}
                    <TransactionAmountFilter
                        bounds={amountBounds}
                        range={amountRange}
                        onRangeChange={resetScroll(setAmountRange)}
                        count={filtered.length}
                        total={total}
                    />
                    <Popover
                        position="bottom-end"
                        trapFocus
                        width={158}
                        onOpen={() => {
                            void loadHiddenTx();
                        }}
                    >
                        <Popover.Target>
                            <Button
                                variant="default"
                                leftSection={<VisibilityIcon width={14} height={14} />}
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
                                    setShown: setShowTransfers,
                                },
                                {
                                    label: "Hidden",
                                    count: hiddenTx == null ? "…" : hiddenCount,
                                    shown: showHidden,
                                    setShown: setShowHidden,
                                },
                            ].map(({ label, count, shown, setShown }) => (
                                <UnstyledButton
                                    key={label}
                                    className="tx-visibility-option"
                                    role="checkbox"
                                    aria-checked={!shown}
                                    onClick={() => resetScroll(setShown)(!shown)}
                                >
                                    <span>
                                        {!shown && <Check width={14} height={14} aria-hidden />}
                                    </span>
                                    {label} ({count})
                                </UnstyledButton>
                            ))}
                        </Popover.Dropdown>
                    </Popover>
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
                <div className="tx-count">
                    <span aria-live={link !== null ? "polite" : undefined}>
                        {linkFailed
                            ? "Link unavailable"
                            : loadingLink
                              ? "Loading selection…"
                              : `${filtered.length} transactions`}
                    </span>
                    {collection && linkedRows.ids.size < linkedRows.size && (
                        <span>· {linkedRows.size - linkedRows.ids.size} unavailable</span>
                    )}
                    {showHidden && hiddenCount > 0 && <span>· {hiddenCount} hidden</span>}
                    {txProgress && (
                        <ProgressRing
                            value={txProgress.total ? txProgress.loaded / txProgress.total : 0}
                            label={`Loading older transactions: ${txProgress.loaded} of ${txProgress.total}`}
                        />
                    )}
                </div>
            </div>

            <div className="glass tx-dock" role="group" aria-label="Transaction actions">
                <DockAction
                    label="Add transaction"
                    icon={Plus}
                    disabled={!activeAccounts.length}
                    onClick={() => openTab("tx-new", {}, "tx-new")}
                />
                <DockAction
                    label="Transfer"
                    icon={ArrowRightArrowLeft}
                    disabled={activeAccounts.length < 2}
                    onClick={() => setTransferring(true)}
                />
                <DockAction
                    label="Find transfers"
                    icon={Binoculars}
                    disabled={activeAccounts.length < 2}
                    onClick={() => openTab("find-transfers", {}, "find-transfers")}
                />
                <DockAction
                    label="Import statement"
                    icon={ArrowDownToLine}
                    onClick={() => openTab("statement-import", {}, "statement-import")}
                />
                {hasSelection && (
                    <div className="tx-dock-context">
                        {selected.size === 1 && <BankOperationLink url={chosen[0]?.bankUrl} />}
                        {!isDemo() && (
                            <DockAction
                                label={copied ? "Transaction link copied" : "Copy transaction link"}
                                icon={copied ? Check : Link}
                                onClick={() => void copyLink()}
                            />
                        )}
                        <DockAction
                            label={`${restore ? "Unhide" : "Hide"} transaction${selected.size === 1 ? "" : "s"}`}
                            icon={restore ? Eye : EyeSlash}
                            disabled={visibilityDisabled}
                            hint={
                                mixedVisibility
                                    ? "Select either hidden or visible transactions, not both"
                                    : "Deselect transfers to change transaction visibility"
                            }
                            onClick={changeVisibility}
                        />
                        {transferIds.length === selected.size ? (
                            <DockAction
                                label="Unmerge"
                                icon={CodeFork}
                                disabled={unmerging}
                                onClick={() => void unmerge()}
                            />
                        ) : (
                            <DockAction
                                label="Merge as transfer"
                                icon={CodeMerge}
                                disabled={!canMerge}
                                hint={
                                    transferIds.length
                                        ? "Select only transfers to unmerge, or only transactions to merge"
                                        : "Select one outflow and one inflow"
                                }
                                onClick={() => setMerging(true)}
                            />
                        )}
                    </div>
                )}
            </div>

            <div className="card tx-table">
                <table className="budget-grid tx-grid ledger-grid">
                    <TransactionHeader
                        selection={
                            <input
                                type="checkbox"
                                aria-label={
                                    hasSelection
                                        ? "Deselect all transactions"
                                        : "Select all transactions"
                                }
                                disabled={!selectionMembers.size}
                                checked={hasSelection && selected.size === selectionMembers.size}
                                ref={(node) => {
                                    if (node)
                                        node.indeterminate =
                                            hasSelection && selected.size < selectionMembers.size;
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
                    <tbody ref={bodyRef}>
                        {padTop > 0 && (
                            <tr aria-hidden="true">
                                <td colSpan={8} style={{ height: padTop, padding: 0, border: 0 }} />
                            </tr>
                        )}
                        {visibleRows.map((item) =>
                            item.kind === "transfer" ? (
                                <TransferRow
                                    key={item.key}
                                    item={item}
                                    selection={selectionBox(item.transferId)}
                                    accountName={(id) => acctName.get(id) ?? "—"}
                                    expanded={expanded.has(item.transferId)}
                                    onToggle={() => toggleTransfer(item.transferId)}
                                    onSplit={() =>
                                        void runTransferAction(
                                            splitTransfer,
                                            "Transfer split",
                                        )(item.transferId)
                                    }
                                    onDelete={() =>
                                        void runTransferAction(
                                            deleteTransferWithLegs,
                                            "Transfer deleted",
                                        )(item.transferId)
                                    }
                                />
                            ) : (
                                renderTxRow(
                                    item.tx,
                                    item.kind === "leg" || item.kind === "split",
                                    item.kind === "split",
                                )
                            ),
                        )}
                        {padBottom > 0 && (
                            <tr aria-hidden="true">
                                <td
                                    colSpan={8}
                                    style={{ height: padBottom, padding: 0, border: 0 }}
                                />
                            </tr>
                        )}
                        {filtered.length === 0 && (
                            <tr>
                                <td
                                    colSpan={8}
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
            {deleting && <DeleteTxDialog tx={deleting} onClose={() => setDeleting(null)} />}
        </div>
    );
}

function DockAction({
    label,
    icon: Icon,
    disabled = false,
    hint,
    onClick,
}: {
    label: string;
    icon: typeof Plus;
    disabled?: boolean;
    hint?: string;
    onClick: () => void;
}) {
    return (
        <Tooltip
            label={disabled && hint != null ? `${label} · ${hint}` : label}
            position="top"
            offset={8}
            openDelay={160}
            events={{ hover: true, focus: true, touch: true }}
        >
            <span
                className="tx-dock-item"
                tabIndex={disabled ? 0 : undefined}
                aria-label={disabled ? label : undefined}
                aria-description={disabled ? hint : undefined}
            >
                <ActionIcon
                    variant="subtle"
                    size={30}
                    aria-label={label}
                    disabled={disabled}
                    onClick={onClick}
                >
                    <Icon width={16} height={16} />
                </ActionIcon>
            </span>
        </Tooltip>
    );
}
