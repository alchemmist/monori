import { useEffect, useRef, useState } from "react";
import useAmountField from "./useAmountField.js";
import type { CSSProperties, ReactNode } from "react";

interface EditableCellProps {
    currency?: boolean;
    draft?: string | null;
    display?: ReactNode;
    onCommit: (value: string) => void;
    label: string;
    type?: React.HTMLInputTypeAttribute;
    align?: CSSProperties["textAlign"];
    placeholder?: ReactNode;
    mask?: (text: string) => string;
    hint?: (text: string) => string;
}

/**
 * Click-to-edit table cell, the text/date sibling of BudgetCell: the row reads
 * as plain text until you click it, then turns into an input. Enter and Tab
 * save, Escape and an unchanged value leave the row alone.
 *
 * `draft` is what the input starts with (the raw value, not the formatted one)
 * and `onCommit` receives the raw string back — parsing belongs to the caller,
 * since a date, a description and an amount each mean something different.
 */
export default function EditableCell({
    draft,
    display,
    onCommit,
    label,
    type = "text",
    align = "left",
    placeholder = "—",
    mask,
    hint,
    currency = false,
}: EditableCellProps) {
    const [editing, setEditing] = useState(false);
    const [value, setValue] = useState("");
    const inputRef = useRef<HTMLInputElement>(null);

    useEffect(() => {
        if (editing) {
            inputRef.current?.focus();
            if (type === "text") inputRef.current?.select();
        }
    }, [editing, type]);

    const start = () => {
        setValue(draft ?? "");
        setEditing(true);
    };

    const commit = () => {
        setEditing(false);
        if (value !== (draft ?? "")) onCommit(value);
    };

    if (editing) {
        if (currency)
            return (
                <AmountEditor
                    label={label}
                    value={value}
                    setValue={setValue}
                    commit={commit}
                    cancel={() => setEditing(false)}
                />
            );
        const suffix = hint?.(value) ?? "";
        return (
            <>
                <input
                    ref={inputRef}
                    type={type}
                    className="tx-edit__input"
                    aria-label={label}
                    style={{ textAlign: align }}
                    value={value}
                    inputMode={mask ? "numeric" : undefined}
                    onChange={(e) => {
                        const input = e.currentTarget;
                        // Leave the caret in place when correcting a segment in the middle.
                        setValue(
                            mask && input.selectionStart === input.value.length
                                ? mask(input.value)
                                : input.value,
                        );
                    }}
                    onBlur={commit}
                    onKeyDown={(e) => {
                        // the ledger listens for keys too, so keep them in here
                        e.stopPropagation();
                        if (e.key === "Enter") commit();
                        if (e.key === "Escape") setEditing(false);
                    }}
                />
                {suffix !== "" && (
                    <span className="tx-edit__hint" aria-hidden="true">
                        <span>{value}</span>
                        {suffix}
                    </span>
                )}
            </>
        );
    }

    const empty = display === "" || display == null;
    return (
        <span
            className={`tx-edit${empty ? " tx-edit_empty" : ""}`}
            role="button"
            tabIndex={0}
            aria-label={label}
            style={{ textAlign: align }}
            onClick={start}
            onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    start();
                }
            }}
        >
            {empty ? placeholder : display}
        </span>
    );
}

function AmountEditor({
    label,
    value,
    setValue,
    commit,
    cancel,
}: {
    label: string;
    value: string;
    setValue: (text: string) => void;
    commit: () => void;
    cancel: () => void;
}) {
    const field = useAmountField(setValue);
    const { ref } = field;
    useEffect(() => {
        ref.current?.focus();
        ref.current?.select();
    }, [ref]);
    return (
        <span className="tx-amount-editor">
            <input
                {...field}
                className="tx-edit__input"
                aria-label={label}
                value={value}
                onBlur={commit}
                onKeyDown={(e) => {
                    e.stopPropagation();
                    if (e.key === "Enter") commit();
                    if (e.key === "Escape") cancel();
                }}
            />
            <span aria-hidden="true">&nbsp;₽</span>
        </span>
    );
}
