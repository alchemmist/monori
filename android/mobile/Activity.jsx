import { t } from "./labels.js";
import React, { useMemo } from "react";
import { useStore } from "@web/store.ts";
import { useNavigate } from "react-router-dom";
const locale = navigator.language;
const digits = new Intl.NumberFormat(locale);
const decimal = new Intl.NumberFormat(locale)
    .formatToParts(1.1)
    .find((p) => p.type === "decimal").value;
export function amount(value, code, signed = false) {
    const raw = String(Math.abs(value)).padStart(3, "0");
    const cents = raw.slice(-2);
    const prefix = value < 0 ? "−" : signed && value > 0 ? "+" : "";
    return `${prefix}${digits.format(BigInt(raw.slice(0, -2)))}${cents === "00" ? "" : decimal + cents} ${code === "RUB" ? "₽" : code}`;
}
export function Activity({ rows, open }) {
    const snapshot = useStore((s) => s.snapshot);
    const navigate = useNavigate();
    const [accounts, categories] = useMemo(
        () =>
            [snapshot.accounts, snapshot.categories].map(
                (list) => new Map(list.map((a) => [a.id, a])),
            ),
        [snapshot],
    );
    return (
        <div className="activity-list">
            {rows.map((tx, i) => {
                const account = accounts.get(tx.accountId);
                const type = tx.transferId
                    ? t("Transfer")
                    : tx.refundOfId
                      ? t("Refund")
                      : tx.splits?.length
                        ? t("Split")
                        : (categories.get(tx.categoryId)?.name ??
                          t(tx.source === "adjustment" ? "Adjustment" : "Uncategorized"));
                const day = tx.date.slice(0, 10);
                return (
                    <React.Fragment key={tx.id}>
                        {day !== rows[i - 1]?.date.slice(0, 10) && (
                            <h3>
                                {new Date(day + "T12:00:00").toLocaleDateString(locale, {
                                    dateStyle: "medium",
                                })}
                            </h3>
                        )}
                        <button
                            onClick={() =>
                                open ? open(tx) : navigate("/transactions?entry=" + tx.id)
                            }
                        >
                            <span>{tx.description || type}</span>
                            <b data-gain={!tx.transferId && tx.amount > 0}>
                                {amount(tx.amount, account?.currency ?? tx.currency ?? "", true)}
                            </b>
                            <small>
                                {account?.name}
                                {tx.description ? " · " + type : ""}
                            </small>
                        </button>
                    </React.Fragment>
                );
            })}
            {!rows.length && <p>{t("No transactions in this view.")}</p>}
        </div>
    );
}
