import { lazy, Suspense, useState } from "react";
import { Button, FocusTrap, Popover, TextInput } from "@mantine/core";
import dayjs from "dayjs";
import { Calendar } from "@gravity-ui/icons";
import EditableCell from "../ui/EditableCell.jsx";
import { fmtDate } from "../format.js";

function CalendarUnavailable() {
    return (
        <div role="alert">
            <p>Calendar could not load. You can still enter dates manually.</p>
            <Button variant="default" onClick={() => globalThis.location.reload()}>
                Reload page
            </Button>
        </div>
    );
}

export const TransactionCalendar = lazy(() =>
    import("./TransactionCalendar.jsx").catch(() => ({ default: CalendarUnavailable })),
);

export type DateRange = [string, string] | null;

interface Props {
    value: DateRange;
    onChange: (value: DateRange) => void;
    latestDate: string | undefined;
}

export default function TransactionDateFilter({ value, onChange, latestDate }: Props) {
    const [opened, setOpened] = useState(false);
    const [draft, setDraft] = useState<[string, string]>(["", ""]);
    const from = parseDateInput(draft[0]);
    const to = parseDateInput(draft[1]);
    const [month, setMonth] = useState("");
    const reversed = to !== "" && from > to;
    return (
        <Popover
            position="bottom-start"
            shadow="md"
            withinPortal
            trapFocus
            opened={opened}
            onChange={setOpened}
        >
            <Popover.Target>
                <Button
                    variant={value !== null ? "light" : "default"}
                    leftSection={<Calendar width={14} height={14} />}
                    onClick={() => {
                        setDraft(value ? [fmtDate(value[0]), fmtDate(value[1])] : ["", ""]);
                        setMonth(value?.[0] ?? latestDate ?? dayjs().format("YYYY-MM-DD"));
                        setOpened(!opened);
                    }}
                >
                    {value !== null ? `${fmtDate(value[0])} – ${fmtDate(value[1])}` : "Date range"}
                </Button>
            </Popover.Target>
            <Popover.Dropdown className="tx-date-filter">
                <FocusTrap.InitialFocus />
                <div className="tx-filter__fields">
                    {([0, 1] as const).map((index) => (
                        <TextInput
                            key={index}
                            inputMode="numeric"
                            autoComplete="off"
                            placeholder="dd.mm.yyyy"
                            label={index === 0 ? "From date" : "To date"}
                            value={draft[index]}
                            onChange={(event) => {
                                const text = maskDate(event.currentTarget.value);
                                setDraft(index === 0 ? [text, draft[1]] : [draft[0], text]);
                                const date = parseDateInput(text);
                                if (date) setMonth(date);
                            }}
                        />
                    ))}
                </div>
                <Suspense fallback={<div role="status">Loading calendar…</div>}>
                    <TransactionCalendar
                        type="range"
                        value={[from || null, to || null]}
                        onChange={([start, end]) => {
                            const first = start != null && start !== "" ? fmtDate(start) : "";
                            const second = end != null && end !== "" ? fmtDate(end) : "";
                            setDraft([first, second]);
                        }}
                        date={month}
                        onDateChange={setMonth}
                    />
                </Suspense>
                {reversed && (
                    <p role="alert" className="tx-filter__error">
                        Start date must not be after end date.
                    </p>
                )}
                <div className="tx-amount-filter__foot">
                    <Button
                        variant="subtle"
                        size="s"
                        onClick={() => {
                            onChange(null);
                            setOpened(false);
                        }}
                    >
                        Reset dates
                    </Button>
                    <Button
                        size="s"
                        disabled={!from || !to || reversed}
                        onClick={() => {
                            onChange([from, to]);
                            setOpened(false);
                        }}
                    >
                        Apply dates
                    </Button>
                </div>
            </Popover.Dropdown>
        </Popover>
    );
}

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

export function TransactionDateCell({
    value,
    onChange,
}: {
    value: string;
    onChange: (date: string) => void;
}) {
    const [opened, setOpened] = useState(false);
    const formatted = value === "" ? "" : fmtDate(value);
    return (
        <div className="tx-date-cell">
            <EditableCell
                label="Date"
                draft={formatted}
                display={formatted}
                mask={maskDate}
                hint={dateHint}
                onCommit={(text) => {
                    const date = parseDateInput(text);
                    if (date && date !== value) onChange(date);
                }}
            />
            <Popover
                position="bottom-start"
                withinPortal
                trapFocus
                returnFocus
                opened={opened}
                onChange={setOpened}
            >
                <Popover.Target>
                    <button
                        type="button"
                        className="tx-date-button"
                        aria-label="Choose date"
                        onClick={() => setOpened(!opened)}
                    >
                        <Calendar width={14} height={14} />
                    </button>
                </Popover.Target>
                {opened && (
                    <Popover.Dropdown className="tx-date-filter tx-date-single">
                        <Suspense fallback={<div role="status">Loading calendar…</div>}>
                            <TransactionCalendar
                                type="default"
                                defaultDate={value}
                                value={value}
                                onChange={(date) => {
                                    setOpened(false);
                                    if (date !== value && date != null) onChange(date);
                                }}
                            />
                        </Suspense>
                    </Popover.Dropdown>
                )}
            </Popover>
        </div>
    );
}
