import { useState } from "react";
import dayjs from "dayjs";
import { fmtDate } from "../format.js";

export function maskDate(text: string) {
    const raw = text.trim();
    if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) return fmtDate(raw);
    // Insert a separator only when the next digit arrives so Backspace works naturally.
    return raw
        .replace(/[/,-]/g, ".")
        .replace(/^(\d{2})(?=\d)/, "$1.")
        .replace(/^(\d{1,2}\.\d{2})(?=\d)/, "$1.");
}

export function dateHint(text: string, reserveYear = false) {
    const parts = text.split(".");
    const index = parts.length - 1;
    const slots = ["\u2007\u2007", "\u2007\u2007", reserveYear ? "\u2007".repeat(4) : ""];
    return slots.slice(index).join(".").slice(parts[index]!.length);
}

export function parseDateInput(text: string) {
    const parts = /^(\d{1,2})\.(\d{1,2})\.(\d{4})$/.exec(maskDate(text));
    if (!parts) return "";
    const date = `${parts[3]}-${parts[2]!.padStart(2, "0")}-${parts[1]!.padStart(2, "0")}`;
    return dayjs(date).format("YYYY-MM-DD") === date ? date : "";
}

export function useDateField(initial: string) {
    const [text, setText] = useState(() => (initial ? fmtDate(initial) : ""));
    const value = parseDateInput(text);
    return { value, invalid: !!text && !value, text, setText };
}
