import { ActionIcon, Popover, TextInput } from "@mantine/core";
import { Calendar } from "@gravity-ui/icons";
import dayjs from "dayjs";
import { Suspense, useState } from "react";
import { fmtDate } from "../format.js";
import { TransactionCalendar } from "./TransactionDateFilter.jsx";
import { maskDate, dateHint, parseDateInput } from "./useDateField.js";
import type { PeriodCalendar } from "../types.js";
import Txt from "../ui/Txt.jsx";
import { selectedRange, standard, validDay, type Selection } from "./syncPeriod.js";
import "./SyncPeriodPicker.css";

const historyStart = "2000-01-01";
const separator = " — ";

function rangeDraft(raw: string, atEnd: boolean) {
    const dates = raw.split(/\s*[—–]\s*|\s+-\s+/);
    const first = maskDate(dates[0] ?? "");
    const split = dates.length === 1 && /^\d{2}\.\d{2}\.\d{5,}$/.test(first);
    const left = split ? first.slice(0, 10) : first;
    const right = maskDate(split ? first.slice(10) : dates.slice(1).join(" "));
    const draft = atEnd ? left + (right ? separator + right : "") : raw;
    return { draft, start: parseDateInput(left), end: parseDateInput(right) };
}

export function SyncPeriodPicker({
    calendar,
    selection,
    onChange,
    disabled,
    archiveSync,
    longHistory,
    verifiedRefresh,
}: {
    calendar: PeriodCalendar;
    selection: Selection;
    onChange: (value: Selection) => void;
    disabled: boolean;
    archiveSync: boolean;
    longHistory: boolean;
    verifiedRefresh: boolean;
}) {
    const [opened, setOpened] = useState(false);
    const [month, setMonth] = useState(calendar.today);
    const range = selectedRange(calendar, selection, archiveSync);
    function displayRange() {
        const { start, end } = range && "start" in range ? range : selection;
        const text =
            selection.draft ??
            (start ? fmtDate(start) + (end ? separator + fmtDate(end) : "") : "");
        const [left = "", ...rest] = text.split(separator);
        const right = rest.length ? rest.join(separator) : undefined;
        const hint =
            right === undefined ? dateHint(left, true) + separator + dateHint("") : dateHint(right);

        return { start, end, text, hint };
    }

    const { start, end, text, hint } = displayRange();
    const incomplete = range === null && (!start || !end);
    const gap = selection.choice === "next_gap";
    const changeDates = (start: string, end: string) =>
        onChange({ choice: gap ? "next_gap" : "custom", start, end });
    const today = calendar.today;
    const year = dayjs(today).subtract(1, "year").add(1, "day").format("YYYY-MM-DD");
    function presetChoices() {
        const shortcuts: [string, Selection | null, string?][] = [
            ["Last day", { choice: "custom", start: today, end: today }],
            ["Last week", { ...standard, choice: "last_7_days" }],
            ["Last month", { ...standard, choice: "last_month" }],
            ["Last year", { choice: "custom", start: year, end: today }],
            [
                "All time",
                archiveSync
                    ? { ...standard, choice: "all_available" }
                    : longHistory
                      ? { choice: "custom", start: historyStart, end: today }
                      : null,
                "This bank cannot confirm the start of its archive",
            ],
        ];
        if (verifiedRefresh)
            shortcuts.push(
                ["Incremental refresh", { ...standard, choice: "incremental" }],
                ["Fill next gap", { choice: "next_gap", start, end }],
            );

        return { shortcuts };
    }

    const { shortcuts } = presetChoices();
    function describeRange() {
        return incomplete
            ? "Choose both dates · DD.MM.YYYY"
            : range === null
              ? `Choose both dates in order, through ${fmtDate(today)} at the latest.`
              : range?.kind === "all_available"
                ? "The bank must confirm the start of each account’s archive after sign-in."
                : range?.kind === "incremental"
                  ? "Recheck recent verified days and read through today."
                  : gap
                    ? "Find the first gap within these dates."
                    : range
                      ? longHistory && start === historyStart && end === today
                          ? "The bank may return only part of its history."
                          : `Inclusive · ${calendar.timezone}`
                      : "Standard sync · No specific date range";
    }
    function calendarDates(): [string | null, string | null] {
        return range === null && end
            ? [null, null]
            : [validDay(start) ? start : null, validDay(end) ? end : null];
    }

    return (
        <div className="sync-period">
            <TextInput
                label="Sync period"
                value={text}
                inputContainer={(children) => (
                    <div className="sync-period__field">
                        {children}
                        <span className="tx-edit__hint" aria-hidden="true">
                            <span>{text}</span>
                            {hint}
                        </span>
                    </div>
                )}
                inputMode="numeric"
                autoComplete="off"
                spellCheck={false}
                disabled={disabled}
                aria-invalid={range === null && !incomplete}
                onChange={(event) => {
                    const node = event.currentTarget;
                    onChange({
                        choice: gap ? "next_gap" : "custom",
                        ...rangeDraft(node.value, node.selectionStart === node.value.length),
                    });
                }}
                rightSection={
                    <Popover
                        position="bottom-end"
                        shadow="md"
                        withinPortal
                        trapFocus
                        zIndex={400}
                        opened={opened && !disabled}
                        onChange={setOpened}
                    >
                        <Popover.Target>
                            <ActionIcon
                                variant="subtle"
                                color="var(--m-text-dim)"
                                aria-label="Open calendar"
                                disabled={disabled}
                                onClick={() => {
                                    setMonth(validDay(start) && start <= today ? start : today);
                                    setOpened(!opened);
                                }}
                            >
                                <Calendar width={17} height={17} />
                            </ActionIcon>
                        </Popover.Target>
                        <Popover.Dropdown className="tx-date-filter">
                            <Suspense fallback={<div role="status">Loading calendar…</div>}>
                                <TransactionCalendar
                                    type="range"
                                    size="xs"
                                    date={month}
                                    onDateChange={setMonth}
                                    maxDate={today}
                                    value={calendarDates()}
                                    onChange={([a, b]) => {
                                        changeDates(a ?? "", b ?? "");
                                        if (b !== null) setOpened(false);
                                    }}
                                />
                            </Suspense>
                        </Popover.Dropdown>
                    </Popover>
                }
            />
            <div className="sync-period__shortcuts">
                {shortcuts.map(([label, choice, hint]) => {
                    const pressed =
                        choice !== null &&
                        choice.choice === selection.choice &&
                        (choice.choice !== "custom" ||
                            (start === choice.start && end === choice.end));
                    return (
                        <button
                            type="button"
                            key={label}
                            disabled={disabled || !choice}
                            title={!choice ? hint : undefined}
                            aria-pressed={pressed}
                            onClick={() => choice && onChange(choice)}
                        >
                            {label}
                        </button>
                    );
                })}
            </div>
            <div className="sync-period__note" aria-live="polite">
                <Txt caption tone={range === null && !incomplete ? "danger" : "secondary"}>
                    {describeRange()}
                </Txt>
                {selection.choice !== "standard" && (
                    <button type="button" disabled={disabled} onClick={() => onChange(standard)}>
                        Reset
                    </button>
                )}
            </div>
        </div>
    );
}
