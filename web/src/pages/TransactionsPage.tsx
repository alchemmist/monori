import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { ActionIcon, Button, CloseButton, Popover, RangeSlider } from "@mantine/core";
import { FTextInput } from "../ui/fields.jsx";
import EditableCell from "../ui/EditableCell.jsx";
import InlineSelect from "../ui/InlineSelect.jsx";
import RowMenu from "../ui/RowMenu.jsx";
import Tag from "../ui/Tag.jsx";
import ProgressRing from "../ui/ProgressRing.jsx";
import {
    ArrowDownToLine,
    ArrowRightArrowLeft,
    ArrowUpToLine,
    Eye,
    EyeSlash,
    Magnifier,
    Plus,
    Sliders,
} from "@gravity-ui/icons";
import { useStore } from "../store.js";
import { orderedGroups, categoriesByGroup } from "../categoryOrder.js";
import { money, moneyCompact, fmtDate, parseRub } from "../format.js";
import { useWindowedRows } from "../useWindowedRows.js";
import { compareTx } from "../mergeTransactions.js";
import DeleteTxDialog from "../components/DeleteTxDialog.jsx";
import ConvertTransferDialog from "../components/ConvertTransferDialog.jsx";
import TransferDialog from "../components/TransferDialog.jsx";
import TransferRow from "../components/TransferRow.jsx";
import TransferSuggestions from "../components/TransferSuggestions.jsx";
import RefundDialog from "../components/RefundDialog.jsx";
import { mergeTransferRows, type TransferTableItem } from "../engine/transfers.js";
import { splitPartTransaction, type EffectiveTransaction } from "../engine/splits.js";
import "./budget.css";
import "./transfers.css";
import type { Id, Transaction } from "../types.js";
import type { SelectOption, SelectSection } from "../ui/InlineSelect.js";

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
    const linkedId = String(new URLSearchParams(window.location.search).get("transactionId"));
    const [query, setQuery] = useState(/^\d+$/.test(linkedId) ? `#${linkedId}` : "");
    const [catFilter, setCatFilter] = useState("all");
    const [yearFilter, setYearFilter] = useState("all");
    const [acctFilter, setAcctFilter] = useState("all");
    const [showHidden, setShowHidden] = useState(query.startsWith("#"));
    const [amountRange, setAmountRange] = useState<[number, number] | null>(null);

    // hidden rows are not in the snapshot at all; the first toggle fetches them
    useEffect(() => {
        if (showHidden) void loadHiddenTx();
    }, [showHidden, loadHiddenTx]);
    const [transferring, setTransferring] = useState(false);
    const [suggesting, setSuggesting] = useState(false);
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
        const kinds = t.amount < 0 ? ["expense"] : t.amount > 0 ? ["income", "expense"] : null;
        const matchingSections = kinds
            ? catSections.filter((section) => kinds.includes(section.kind ?? ""))
            : catSections;
        if (!cur || !cur.archived) return [uncategorized, ...matchingSections];
        const g = groupById.get(cur.groupId);
        const opt = { value: String(cur.id), label: cur.name };
        const clone = matchingSections.map((s) => ({ ...s, options: [...s.options] }));
        if (kinds && !kinds.includes(g?.kind ?? "")) return [uncategorized, ...clone];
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

    // merged (and sorted) once here, so typing in the search box only refilters
    // instead of re-sorting the whole ledger on every keystroke
    const combined = useMemo(() => {
        if (!showHidden || hiddenTx == null || hiddenTx.length === 0) return snapshot.transactions;
        return [...snapshot.transactions, ...hiddenTx].sort(compareTx);
    }, [snapshot.transactions, hiddenTx, showHidden]);

    const transactionAmounts = useMemo(
        () => new Map([...snapshot.transactions, ...(hiddenTx ?? [])].map((t) => [t.id, t.amount])),
        [snapshot.transactions, hiddenTx],
    );

    const years = useMemo(() => {
        const s = new Set(combined.map((t) => t.date.slice(0, 4)));
        return [...s].sort().reverse();
    }, [combined]);

    // Apply every existing filter first. The amount slider's bounds come from
    // this set, so changing search/category/year/account always recalculates
    // the available range instead of leaving stale global limits.
    const amountSourceRows = useMemo(() => {
        const q = query.trim().toLowerCase();
        let rows = combined;
        if (yearFilter !== "all") rows = rows.filter((t) => t.date.startsWith(yearFilter));
        if (acctFilter !== "all") rows = rows.filter((t) => t.accountId === +acctFilter);
        if (catFilter === "none")
            rows = rows.filter(
                (t) => t.categoryId == null && (t.splits == null || t.splits.length === 0),
            );
        else if (catFilter !== "all")
            rows = rows.filter(
                (t) =>
                    t.categoryId === +catFilter ||
                    (t.splits?.some((part) => part.categoryId === +catFilter) ?? false),
            );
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
    }, [combined, query, catFilter, yearFilter, acctFilter]);

    // signed, not absolute: income and expenses live on opposite sides of zero,
    // and a range that ignores the sign cannot tell "-500 ₽" from "+500 ₽"
    const amountBounds = useMemo<[number, number] | null>(() => {
        if (!amountSourceRows.length) return null;
        let min = Infinity;
        let max = -Infinity;
        for (const t of amountSourceRows) {
            min = Math.min(min, t.amount);
            max = Math.max(max, t.amount);
        }
        return [min, max];
    }, [amountSourceRows]);

    // the slider works in whole roubles: a kopeck step would make the handles
    // unreachable by keyboard and give the drag a needless 100x resolution
    const amountStep = useMemo(() => {
        if (!amountBounds) return 100;
        const span = (amountBounds[1] - amountBounds[0]) / 100;
        if (span >= 100_000) return 100_00;
        if (span >= 10_000) return 10_00;
        return 100;
    }, [amountBounds]);

    // An untouched slider means "no amount filter", not "the range as it looked
    // when the page loaded" — pinning the selection to the bounds would hide
    // every row that later moves outside them: a transaction just unhidden by
    // the toggle, or one whose amount was edited in place.
    const effectiveAmountRange = useMemo<[number, number] | null>(() => {
        if (!amountBounds || !amountRange) return null;
        // a selection that no longer overlaps the filtered data stops filtering
        if (amountRange[1] < amountBounds[0] || amountRange[0] > amountBounds[1]) return null;
        return [
            Math.max(amountRange[0], amountBounds[0]),
            Math.min(amountRange[1], amountBounds[1]),
        ];
    }, [amountBounds, amountRange]);

    const filtered = useMemo(() => {
        if (!effectiveAmountRange) return amountSourceRows;
        return amountSourceRows.filter(
            (t) => t.amount >= effectiveAmountRange[0] && t.amount <= effectiveAmountRange[1],
        );
    }, [amountSourceRows, effectiveAmountRange]);

    // the two legs of a transfer are one row here; every item is still exactly
    // one row tall, so the windowing math below stays on a fixed row height
    const items = useMemo<LedgerItem[]>(() => {
        const merged = mergeTransferRows(filtered, snapshot.transactions, expanded);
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
    }, [filtered, snapshot.transactions, expanded]);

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
        const editable = !splitPart && isEditable(t, leg);
        const splits = t.splits ?? [];
        const sourceTransaction = snapshot.transactions.find(
            (transaction) => transaction.id === transactionId,
        );
        return (
            <tr
                key={leg ? `l${t.id}` : t.id}
                data-transaction-id={transactionId}
                className={`cat-row${leg ? " tx-row_leg" : ""}${splitPart ? " tx-row_leg" : ""}${t.hidden === true ? " tx-hidden-row" : ""}`}
            >
                <td style={{ textAlign: "left" }} className="num">
                    {editable ? (
                        <EditableCell
                            label="Date"
                            type="date"
                            width={112}
                            draft={t.date.slice(0, 10)}
                            display={fmtDate(t.date)}
                            onCommit={(v) => {
                                if (v)
                                    void updateTransaction(transactionId, {
                                        // keep whatever time the row carried, so a row
                                        // edited by hand still sorts where it did
                                        date: t.date.length > 10 ? v + t.date.slice(10) : v,
                                    });
                            }}
                        />
                    ) : (
                        fmtDate(t.date)
                    )}
                </td>
                <td
                    style={{
                        textAlign: "left",
                        maxWidth: 380,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                    }}
                >
                    {editable ? (
                        <EditableCell
                            label="Description"
                            width={220}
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
                    {!leg && "refundOfId" in t && t.refundOfId != null && (
                        <Button
                            variant="subtle"
                            size="compact-xs"
                            style={{ marginLeft: 8 }}
                            onClick={() => jumpToTransaction(t.refundOfId!)}
                        >
                            refund
                        </Button>
                    )}
                    {splits.length > 0 && !leg && (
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
                    {t.transferId == null && !leg && (
                        <ActionIcon
                            className="tx-row-action"
                            size={24}
                            variant="subtle"
                            aria-label={
                                t.hidden === true ? "Unhide transaction" : "Hide transaction"
                            }
                            title={t.hidden === true ? "Unhide transaction" : "Hide transaction"}
                            onClick={() =>
                                t.hidden === true ? unhideTx(transactionId) : hideTx(transactionId)
                            }
                        >
                            {t.hidden === true ? (
                                <Eye width={14} height={14} />
                            ) : (
                                <EyeSlash width={14} height={14} />
                            )}
                        </ActionIcon>
                    )}
                </td>
                <td style={{ textAlign: "left", color: "var(--m-text-dim)" }}>{t.bankCategory}</td>
                <td>
                    {editable ? (
                        <EditableCell
                            label="Amount"
                            align="right"
                            width={96}
                            draft={String(t.amount / 100)}
                            display={
                                <span className={`money num ${t.amount > 0 ? "money_pos" : ""}`}>
                                    {money(t.amount)}
                                </span>
                            }
                            onCommit={(v) => {
                                // typed in rubles, stored in kopecks; the sign is
                                // part of what you type, so an expense keeps its
                                // minus and a refund can be flipped to income
                                if (!v.trim()) return;
                                const kop = parseRub(v);
                                if (kop != null && kop !== t.amount)
                                    void updateTransaction(transactionId, { amount: kop });
                            }}
                        />
                    ) : (
                        <span className={`money num ${t.amount > 0 ? "money_pos" : ""}`}>
                            {money(t.amount)}
                        </span>
                    )}
                    {!leg && t.refundIds != null && t.refundIds.length > 0 && (
                        <Button
                            variant="subtle"
                            size="compact-xs"
                            className="tx-refund-amount"
                            onClick={() => jumpToTransaction(t.refundIds![0]!)}
                        >
                            refunded ·{" "}
                            {money(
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
                <td style={{ textAlign: "left" }}>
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
                <td style={{ textAlign: "left" }}>
                    {splitPart ? (
                        <InlineSelect
                            small
                            borderless
                            searchable
                            placeholder="—"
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
                            placeholder="—"
                            value={t.categoryId != null ? String(t.categoryId) : null}
                            onChange={(v) => setTxCategory(transactionId, v ? +v : null)}
                            data={catSectionsFor(t)}
                        />
                    )}
                </td>
                <td style={{ textAlign: "left" }}>
                    {editable ? (
                        <EditableCell
                            label="Comment"
                            width={130}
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
                                    t.transferId == null &&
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
        <div className="fade-in">
            <div className="budget-toolbar">
                <h1 className="page-title" style={{ margin: 0 }}>
                    Transactions
                </h1>
                <FTextInput
                    value={query}
                    onChange={(e) => resetScroll(setQuery)(e.target.value)}
                    placeholder="Search description or comment"
                    label={<Magnifier style={{ marginInline: 6 }} width={14} height={14} />}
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
                    value={catFilter}
                    onChange={resetScroll(setCatFilter)}
                    data={[
                        { value: "all", label: "All categories" },
                        { value: "none", label: "Uncategorized" },
                        ...catOptions,
                    ]}
                    searchable
                />
                <InlineSelect
                    value={yearFilter}
                    onChange={resetScroll(setYearFilter)}
                    data={[{ value: "all", label: "All years" }, ...years]}
                />
                {activeAccounts.length > 1 && (
                    <InlineSelect
                        value={acctFilter}
                        onChange={resetScroll(setAcctFilter)}
                        data={[{ value: "all", label: "All accounts" }, ...acctOptions]}
                    />
                )}
                <Button
                    variant={showHidden ? "light" : "default"}
                    size="m"
                    aria-pressed={showHidden}
                    onClick={() => setShowHidden((v) => !v)}
                    leftSection={
                        showHidden ? (
                            <Eye width={14} height={14} />
                        ) : (
                            <EyeSlash width={14} height={14} />
                        )
                    }
                >
                    Hidden
                </Button>
                {amountBounds && amountBounds[0] !== amountBounds[1] && (
                    <Popover position="bottom-start" shadow="md" width={272} withinPortal>
                        <Popover.Target>
                            <Button
                                variant={effectiveAmountRange ? "light" : "default"}
                                size="m"
                                className="tx-amount-filter__button"
                                leftSection={<Sliders width={14} height={14} />}
                                // compact on the button so the toolbar does not
                                // reflow on every drag; exact figures are inside
                                title={
                                    effectiveAmountRange
                                        ? `${money(effectiveAmountRange[0])} … ${money(effectiveAmountRange[1])}`
                                        : "Filter by amount"
                                }
                            >
                                {effectiveAmountRange
                                    ? `${moneyCompact(effectiveAmountRange[0])} … ${moneyCompact(effectiveAmountRange[1])} ₽`
                                    : "Amount"}
                            </Button>
                        </Popover.Target>
                        <Popover.Dropdown className="tx-amount-filter">
                            {/* the live selection is spelled out here instead of
                                in drag tooltips, which would escape the panel */}
                            <div className="tx-amount-filter__head">
                                <span>Amount</span>
                                <span className="tx-amount-filter__selection">
                                    {money((effectiveAmountRange ?? amountBounds)[0])} …{" "}
                                    {money((effectiveAmountRange ?? amountBounds)[1])}
                                </span>
                            </div>
                            <RangeSlider
                                aria-label="Amount range"
                                min={amountBounds[0]}
                                max={amountBounds[1]}
                                step={amountStep}
                                value={effectiveAmountRange ?? amountBounds}
                                label={null}
                                // zero is the line between spending and income:
                                // mark it so the two halves stay legible
                                {...(amountBounds[0] < 0 && amountBounds[1] > 0
                                    ? { marks: [{ value: 0, label: "0" }] }
                                    : {})}
                                onChange={(value) => {
                                    window.scrollTo({ top: 0 });
                                    setAmountRange(value);
                                }}
                            />
                            {/* the reachable ends of the scale, below the track:
                                the drag tooltips own the space above it */}
                            <div className="tx-amount-filter__scale">
                                <span>{money(amountBounds[0])}</span>
                                <span>{money(amountBounds[1])}</span>
                            </div>
                            <div className="tx-amount-filter__foot">
                                <span>
                                    {filtered.length} of {amountSourceRows.length} shown
                                </span>
                                <Button
                                    variant="subtle"
                                    size="s"
                                    disabled={!amountRange}
                                    onClick={() => setAmountRange(null)}
                                >
                                    Reset
                                </Button>
                            </div>
                        </Popover.Dropdown>
                    </Popover>
                )}
                <div style={{ flex: 1 }} />
                <Button
                    variant="default"
                    size="m"
                    onClick={() => openTab("tx-new", {}, "tx-new")}
                    disabled={!activeAccounts.length}
                    leftSection={<Plus width={14} height={14} />}
                >
                    Add transaction
                </Button>
                <Button
                    variant="default"
                    size="m"
                    onClick={() => setTransferring(true)}
                    disabled={activeAccounts.length < 2}
                    leftSection={<ArrowRightArrowLeft width={14} height={14} />}
                >
                    Transfer
                </Button>
                <Button
                    variant="default"
                    size="m"
                    onClick={() => setSuggesting(true)}
                    disabled={activeAccounts.length < 2}
                >
                    Find transfers
                </Button>
                <Button
                    variant="filled"
                    size="m"
                    onClick={() => openTab("statement-import", {}, "statement-import")}
                    leftSection={<ArrowDownToLine width={14} height={14} />}
                >
                    Import statement
                </Button>
            </div>

            <div
                style={{
                    marginBottom: 10,
                    color: "var(--m-text-dim)",
                    fontSize: 12,
                    display: "flex",
                    alignItems: "center",
                    gap: 10,
                }}
            >
                <span>{filtered.length} transactions</span>
                {showHidden && hiddenTx && <span>{hiddenTx.length} hidden shown</span>}
                {txProgress && (
                    <ProgressRing
                        value={txProgress.total ? txProgress.loaded / txProgress.total : 0}
                        label={`Loading older transactions: ${txProgress.loaded} of ${txProgress.total}`}
                    />
                )}
            </div>

            <div className="card tx-table">
                <table className="budget-grid tx-grid">
                    <thead>
                        <tr>
                            <th style={{ textAlign: "left", width: 90 }}>Date</th>
                            <th style={{ textAlign: "left" }}>Description</th>
                            <th style={{ textAlign: "left", width: 140 }}>Bank category</th>
                            <th style={{ width: 180 }}>Amount</th>
                            <th style={{ textAlign: "left", width: 150 }}>Account</th>
                            <th style={{ textAlign: "left", width: 190 }}>Category</th>
                            <th style={{ textAlign: "left", width: 170 }}>Comment</th>
                        </tr>
                    </thead>
                    <tbody ref={bodyRef}>
                        {padTop > 0 && (
                            <tr aria-hidden="true">
                                <td colSpan={7} style={{ height: padTop, padding: 0, border: 0 }} />
                            </tr>
                        )}
                        {visibleRows.map((item) =>
                            item.kind === "transfer" ? (
                                <TransferRow
                                    key={item.key}
                                    item={item}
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
                                    colSpan={7}
                                    style={{ height: padBottom, padding: 0, border: 0 }}
                                />
                            </tr>
                        )}
                        {filtered.length === 0 && (
                            <tr>
                                <td
                                    colSpan={7}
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
            {suggesting && <TransferSuggestions onClose={() => setSuggesting(false)} />}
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
