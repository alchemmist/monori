import { submitOnEnter } from "../ui/submitOnEnter.js";
import { lazy, Suspense, useState } from "react";
import { Button, FocusTrap, Popover, TextInput } from "@mantine/core";
import dayjs from "dayjs";
import { Calendar } from "@gravity-ui/icons";
import { FTextInput } from "../ui/fields.jsx";
import { maskDate, dateHint, parseDateInput, type useDateField } from "./useDateField.js";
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
            width={286}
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
            <Popover.Dropdown className="tx-date-filter" onKeyDown={submitOnEnter}>
                <FocusTrap.InitialFocus />
                <div className="tx-filter__fields">
                    {([0, 1] as const).map((index) => (
                        <TextInput
                            key={index}
                            size="xs"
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
                            const first = start != null ? fmtDate(start) : "";
                            const second = end != null ? fmtDate(end) : "";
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
                        data-enter-submit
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

function DateButton({
    value,
    onChange,
    label = "Choose date",
}: {
    value: string;
    onChange: (date: string) => void;
    label?: string;
}) {
    const [opened, setOpened] = useState(false);
    return (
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
                    aria-label={label}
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
                            {...(value ? { defaultDate: value } : {})}
                            value={value || null}
                            onChange={(date) => {
                                setOpened(false);
                                if (date !== value && date != null) onChange(date);
                            }}
                        />
                    </Suspense>
                </Popover.Dropdown>
            )}
        </Popover>
    );
}

export function DateField({
    field,
    label,
    title,
}: {
    field: ReturnType<typeof useDateField>;
    label: string;
    title?: string;
}) {
    return (
        <FTextInput
            label={label}
            title={title}
            placeholder="dd.mm.yyyy"
            inputMode="numeric"
            autoComplete="off"
            value={field.text}
            onChange={(event) => field.setText(maskDate(event.currentTarget.value))}
            aria-invalid={field.invalid}
            rightSectionPointerEvents="all"
            rightSection={
                <DateButton
                    label={`Choose ${label}`}
                    value={field.value}
                    onChange={(date) => field.setText(fmtDate(date))}
                />
            }
        />
    );
}

export function TransactionDateCell({
    value,
    onChange,
    onInvalid,
    label = "Date",
}: {
    value: string;
    onChange: (date: string) => void;
    onInvalid?: (text: string) => void;
    label?: string;
}) {
    // Draft forms retain invalid edits; a ledger cell only commits valid dates.
    const current = onInvalid ? parseDateInput(value) : value;
    const formatted = current ? fmtDate(current) : value;
    return (
        <div className="tx-date-cell">
            <EditableCell
                label={label}
                draft={formatted}
                display={formatted}
                mask={maskDate}
                hint={dateHint}
                onCommit={(text) => {
                    const date = parseDateInput(text);
                    if (!date) onInvalid?.(text);
                    else if (date !== value) onChange(date);
                }}
            />
            <DateButton
                label={`Choose ${label.toLowerCase()}`}
                value={current}
                onChange={onChange}
            />
        </div>
    );
}
