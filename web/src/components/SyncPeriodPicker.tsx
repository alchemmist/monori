import { ActionIcon, Popover, TextInput } from "@mantine/core";
import { Calendar } from "@gravity-ui/icons";
import dayjs from "dayjs";
import { Suspense, useLayoutEffect, useRef, useState } from "react";
import { TransactionCalendar } from "./TransactionDateFilter.jsx";
import type { PeriodCalendar } from "../types.js";
import Txt from "../ui/Txt.jsx";
import { selectedRange, standard, validDay, type Selection } from "./syncPeriod.js";
import { displayDay, editMask, emptyMask } from "./syncDateMask.js";
import "./SyncPeriodPicker.css";

export function SyncPeriodPicker({
    calendar,
    selection,
    onChange,
    disabled,
    archiveSync,
    verifiedRefresh,
}: {
    calendar: PeriodCalendar;
    selection: Selection;
    onChange: (value: Selection) => void;
    disabled: boolean;
    archiveSync: boolean;
    verifiedRefresh: boolean;
}) {
    const [opened, setOpened] = useState(false);
    const [month, setMonth] = useState(calendar.today);
    const input = useRef<HTMLInputElement>(null);
    const cursor = useRef<number | null>(null);
    useLayoutEffect(() => {
        if (cursor.current !== null) {
            input.current?.setSelectionRange(cursor.current, cursor.current);
            cursor.current = null;
        }
    });
    const range = selectedRange(calendar, selection, archiveSync);
    const { start, end } = range && "start" in range ? range : selection;
    const masked = `${displayDay(start)} — ${displayDay(end)}`;
    const text = masked === emptyMask ? "" : masked;
    const incomplete = range === null && masked.includes("_");
    const gap = selection.choice === "next_gap";
    const changeDates = (start: string, end: string) =>
        onChange({ choice: gap ? "next_gap" : "custom", start, end });
    const today = calendar.today;
    const year = dayjs(today).subtract(1, "year").add(1, "day").format("YYYY-MM-DD");
    const shortcuts: [string, Selection | null, string?][] = [
        ["Last hour", null, "This bank supports whole days only"],
        ["Last day", { choice: "custom", start: today, end: today }],
        ["Last week", { ...standard, choice: "last_7_days" }],
        ["Last month", { ...standard, choice: "last_month" }],
        ["Last year", { choice: "custom", start: year, end: today }],
        [
            "All time",
            archiveSync ? { ...standard, choice: "all_available" } : null,
            "This bank cannot confirm the start of its archive",
        ],
    ];
    if (verifiedRefresh)
        shortcuts.push(
            ["Incremental refresh", { ...standard, choice: "incremental" }],
            ["Fill next gap", { choice: "next_gap", start, end }],
        );
    return (
        <div className="sync-period">
            <TextInput
                ref={input}
                label="Sync period"
                value={text}
                placeholder={emptyMask}
                inputMode="numeric"
                autoComplete="off"
                spellCheck={false}
                disabled={disabled}
                aria-invalid={range === null && !incomplete}
                onChange={(event) => {
                    const node = event.currentTarget;
                    const edit = editMask(
                        text,
                        node.value,
                        node.selectionStart ?? node.value.length,
                        event.nativeEvent instanceof InputEvent &&
                            event.nativeEvent.inputType === "deleteContentBackward",
                    );
                    cursor.current = edit.cursor;
                    changeDates(edit.start, edit.end);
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
                                color="gray"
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
                                    value={
                                        range === null && end
                                            ? [null, null]
                                            : [
                                                  validDay(start) ? start : null,
                                                  validDay(end) ? end : null,
                                              ]
                                    }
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
                    {incomplete
                        ? "Choose both dates · DD.MM.YYYY"
                        : range === null
                          ? `Choose both dates in order, through ${displayDay(today)} at the latest.`
                          : range?.kind === "all_available"
                            ? "The bank must confirm the start of each account’s archive after sign-in."
                            : range?.kind === "incremental"
                              ? "Recheck recent verified days and read through today."
                              : gap
                                ? "Find the first gap within these dates."
                                : range
                                  ? `Inclusive · ${calendar.timezone}`
                                  : "Standard sync · No specific date range"}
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
