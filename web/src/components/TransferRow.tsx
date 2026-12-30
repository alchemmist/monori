import { allLabels, type Column } from "./transactionColumns.js";
import { ArrowRightArrowLeft, ChevronDown, ChevronRight } from "@gravity-ui/icons";
import { money, fmtDate } from "../format.js";
import type { TransferTableItem } from "../engine/transfers.js";

type MergedTransfer = Extract<TransferTableItem, { kind: "transfer" }>;

/**
 * One transfer, rendered as a single row where the ledger holds two.
 *
 * The account and category columns are merged away: there is nothing to pick on
 * either leg, and the whole point of the row is to read "out of A, into B" in
 * one line. The amount is shown unsigned and untinted — a transfer nets to zero,
 * so neither red nor green would be telling the truth.
 */
export default function TransferRow({
    visible = allLabels,
    item,
    selection,
    accountName,
    expanded,
    onToggle,
}: {
    visible?: Column[];
    item: MergedTransfer;
    selection?: React.ReactNode;
    accountName: (accountId: number) => string;
    expanded: boolean;
    onToggle: () => void;
}) {
    const from = accountName(item.out.accountId);
    const to = accountName(item.in.accountId);
    const sameDay = item.out.date.slice(0, 10) === item.in.date.slice(0, 10);
    const note = item.out.comment || item.in.comment;
    const Chevron = expanded ? ChevronDown : ChevronRight;

    const details = visible.filter((c) => !["Date", "Description", "Amount"].includes(c)).length;
    const toggle = (
        <button
            type="button"
            className="tx-transfer__toggle"
            onClick={onToggle}
            aria-expanded={expanded}
            aria-label={expanded ? "Hide both transactions" : "Show both transactions"}
        >
            <Chevron width={12} height={12} />
        </button>
    );
    const fallbackToggle = !visible.includes("Description") && toggle;
    function renderAccounts() {
        return (
            <>
                {visible.includes("Date") && (
                    <td style={{ textAlign: "left" }} className="num tx-date">
                        {fallbackToggle}
                        {fmtDate(item.out.date)}
                        {!sameDay && (
                            <span className="tx-transfer__second-date">
                                {fmtDate(item.in.date)}
                            </span>
                        )}
                    </td>
                )}
                {visible.includes("Description") && (
                    <td style={{ textAlign: "left" }}>
                        {toggle}
                        <ArrowRightArrowLeft className="tx-transfer__icon" width={14} height={14} />
                        <span className="tx-transfer__route">
                            <span className="tx-transfer__account">{from}</span>
                            <span className="tx-transfer__arrow" aria-label="to">
                                →
                            </span>
                            <span className="tx-transfer__account">{to}</span>
                        </span>
                        {note && <span className="tx-transfer__note">{note}</span>}
                    </td>
                )}
            </>
        );
    }
    return (
        <tr className="cat-row tx-row_transfer">
            <td className="tx-selection">{selection}</td>
            {renderAccounts()}
            {visible.includes("Amount") && (
                <td>
                    {!visible.includes("Date") && fallbackToggle}
                    <span className="money num tx-transfer__amount">{money(item.amount)}</span>
                </td>
            )}
            {details > 0 && (
                <td colSpan={details} style={{ textAlign: "left" }}>
                    {visible.length === details && fallbackToggle}
                    <span className="tx-transfer__label">Transfer</span>
                </td>
            )}
        </tr>
    );
}
