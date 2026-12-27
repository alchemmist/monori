import { transactionAmount, transactionMoney } from "../ledgerControls.js";
import { rowTransactionId } from "../ledgerControls.js";
import { Button } from "@mantine/core";
import EditableCell from "../../ui/EditableCell.jsx";
import InlineSelect from "../../ui/InlineSelect.jsx";
import Tag from "../../ui/Tag.jsx";
import { BranchesRight, ChevronDown, ChevronRight } from "@gravity-ui/icons";
import { amountInput, fmtDate, parseRub } from "../../format.js";
import { TransactionDateCell } from "../../components/TransactionDateFilter.jsx";
import { type EffectiveTransaction } from "../../engine/splits.js";
import "../budget.css";
import "../transfers.css";
import type { Id, Transaction } from "../../types.js";

import type { ControlsModel } from "./useTransactionControls.js";
import type { QueryResultModel } from "./useTransactionQuery.js";
import type { InteractionsModel } from "./useTransactionInteractions.jsx";
export function transactionRow(
    controls: ControlsModel,
    queryResult: QueryResultModel,
    interactions: InteractionsModel,
) {
    const {
        snapshot,
        setTxCategory,
        setTxAccount,
        replaceTransactionSplits,
        updateTransaction,
        notify,
        focusId,
        pair,
        customRange,
        visible,
        expanded,
        acctName,
        acctOptionsFor,
        catById,
        catSectionsFor,
    } = controls;
    const { currencyOf, refundTotals } = queryResult;
    const { legBox, selectionBox, toggleSplit, jumpToTransaction } = interactions;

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

    const renderTxRow = function renderTxRow(
        t: Transaction | EffectiveTransaction,
        index: number,
        leg: boolean,
        splitPart = false,
    ) {
        const transactionId = rowTransactionId(t);
        if (transactionId == null) return null;
        const rowDetails = () => {
            const currency = currencyOf(t);
            const amount =
                currency && currency !== "RUB"
                    ? transactionAmount.format(t.amount / 100)
                    : transactionMoney(t.amount);
            // Historical assignments stay visible without becoming searchable choices.
            const categoryLabel =
                t.categoryId != null ? catById.get(t.categoryId)?.name : undefined;
            const editable = !splitPart && isEditable(t, leg);
            const splits = t.splits ?? [];
            const splitExpanded = expanded.has(`s${transactionId}`);
            const Chevron = splitExpanded ? ChevronDown : ChevronRight;
            return { currency, amount, splits, editable, splitExpanded, Chevron, categoryLabel };
        };
        const { currency, amount, splits, editable, splitExpanded, Chevron, categoryLabel } =
            rowDetails();
        const renderRowStart = () => (
            <>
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
            </>
        );
        const renderDescriptionDetails = () => (
            <>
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
            </>
        );
        const renderDescription = () =>
            visible.includes("Description") && (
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
                            <BranchesRight className="tx-transfer__icon" width={14} height={14} />
                        </>
                    )}
                    {renderDescriptionDetails()}
                </td>
            );
        const renderAmount = () =>
            visible.includes("Amount") && (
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
                            refunded · {transactionMoney(refundTotals[t.id]!)}
                        </Button>
                    )}
                </td>
            );
        const renderBankDetails = () => (
            <>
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
            </>
        );
        const renderFixedCategory = () => (
            <>
                <span style={{ color: "var(--m-text-faint)", paddingLeft: 4 }}>
                    {t.transferId != null
                        ? "—"
                        : t.hidden === true
                          ? (categoryLabel ?? "—")
                          : "Split"}
                </span>
            </>
        );
        const renderCategory = () =>
            visible.includes("Category") && (
                <td className="tx-cell" style={{ textAlign: "left" }}>
                    {!splitPart &&
                    (t.transferId != null || t.hidden === true || splits.length > 0) ? (
                        renderFixedCategory()
                    ) : (
                        <InlineSelect
                            small
                            borderless
                            searchable
                            placeholder={categoryLabel ?? "—"}
                            value={t.categoryId != null ? String(t.categoryId) : null}
                            onChange={(v) => {
                                if (!splitPart) return setTxCategory(transactionId, v ? +v : null);
                                if (v !== "") void setSplitCategory(t, +v);
                            }}
                            data={catSectionsFor(t)}
                        />
                    )}
                </td>
            );
        const renderComment = () =>
            visible.includes("Comment") && (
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
                </td>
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
                {renderRowStart()}
                {renderDescription()}
                {renderAmount()}
                {renderBankDetails()}
                {renderCategory()}
                {renderComment()}
            </tr>
        );
    };

    return { renderTxRow };
}
