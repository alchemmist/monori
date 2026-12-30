import { demoSession } from "../demo/session.js";
import { useState } from "react";
import { amountInput, normalizeKop, parseRub } from "../format.js";
import useAmountField from "../ui/useAmountField.js";

/**
 * Inline-editable budget amount. Click (or focus+Enter) to edit; Enter saves,
 * Escape cancels. Recalculation happens in the same frame via the store.
 */
interface BudgetCellProps {
    value: number;
    onChange: (value: number) => void;
    onSelect?: () => void;
    tabIndex?: number;
}

export default function BudgetCell({ value, onChange, onSelect, tabIndex = 0 }: BudgetCellProps) {
    const normalizedValue = normalizeKop(value);
    const display = amountInput(normalizedValue);
    const [editing, setEditing] = useState(false);
    const [baseline, setBaseline] = useState(normalizedValue);
    const [draft, setDraft] = useState("");
    const amount = useAmountField(setDraft);

    const start = () => {
        onSelect?.();
        setBaseline(normalizedValue);
        setDraft(display);
        setEditing(true);
    };

    const commit = () => {
        const kop = parseRub(draft);
        setEditing(false);
        if (kop !== null && kop !== baseline && kop !== normalizedValue) onChange(kop);
    };

    if (demoSession()?.writable === false)
        return <span className="budget-cell money num">{display || "0"}</span>;

    if (editing) {
        return (
            <input
                {...amount}
                className="budget-cell__input"
                value={draft}
                placeholder="0"
                autoFocus
                onFocus={(e) => e.target.select()}
                onBlur={commit}
                onKeyDown={(e) => {
                    if (e.key === "Enter") commit();
                    if (e.key === "Escape") setEditing(false);
                    if (e.key === "Tab") commit();
                }}
            />
        );
    }

    return (
        <span
            className="budget-cell money num"
            role="button"
            tabIndex={tabIndex}
            onClick={start}
            onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    start();
                }
            }}
            style={{ color: normalizedValue ? "var(--m-text)" : "var(--m-text-faint)" }}
        >
            {display || "0"}
        </span>
    );
}
