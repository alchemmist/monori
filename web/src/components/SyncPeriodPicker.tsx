import { NativeSelect, TextInput } from "@mantine/core";
import { Suspense, useState } from "react";
import { TransactionCalendar } from "./TransactionDateFilter.jsx";
import type { PeriodCalendar } from "../types.js";
import Txt from "../ui/Txt.jsx";

import { selectedRange, type Choice, type Selection } from "./syncPeriod.js";
const labels: Record<Choice, string> = {
    standard: "Standard sync",
    last_7_days: "Last 7 days",
    last_30_days: "Last 30 days",
    this_month: "This month",
    last_month: "Last month",
    last_3_months: "Last 3 calendar months",
    this_year: "This year",
    custom: "Custom dates",
    all_available: "All available history",
    incremental: "Incremental refresh",
    next_gap: "Fill next gap",
};

function isChoice(value: string): value is Choice {
    return Object.hasOwn(labels, value);
}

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
    const [month, setMonth] = useState(selection.start || calendar.today);
    const range = selectedRange(calendar, selection, archiveSync);
    return (
        <>
            <NativeSelect
                label="Sync period"
                disabled={disabled}
                value={selection.choice}
                onChange={(e) => {
                    const choice = e.currentTarget.value;
                    if (isChoice(choice)) onChange({ ...selection, choice });
                }}
            >
                {Object.entries(labels)
                    .filter(([key]) => archiveSync || key !== "all_available")
                    .filter(
                        ([key]) => verifiedRefresh || (key !== "incremental" && key !== "next_gap"),
                    )
                    .map(([key, label]) => (
                        <option key={key} value={key}>
                            {label}
                        </option>
                    ))}
            </NativeSelect>
            {(selection.choice === "custom" || selection.choice === "next_gap") && (
                <div
                    style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(min(150px, 100%), 1fr))",
                        gap: 8,
                    }}
                >
                    <TextInput
                        disabled={disabled}
                        type="date"
                        label="From"
                        value={selection.start}
                        max={calendar.today}
                        onChange={(e) => {
                            const start = e.currentTarget.value;
                            if (start) setMonth(start);
                            onChange({ ...selection, start });
                        }}
                    />
                    <TextInput
                        disabled={disabled}
                        type="date"
                        label="Through"
                        value={selection.end}
                        min={selection.start}
                        max={calendar.today}
                        onChange={(e) => {
                            const end = e.currentTarget.value;
                            if (end) setMonth(end);
                            onChange({ ...selection, end });
                        }}
                    />
                    <div
                        className="tx-date-filter"
                        inert={disabled}
                        style={{ gridColumn: "1 / -1", width: "100%" }}
                    >
                        <Suspense fallback={<div role="status">Loading calendar…</div>}>
                            <TransactionCalendar
                                type="range"
                                size="xs"
                                date={month}
                                onDateChange={setMonth}
                                maxDate={calendar.today}
                                value={[selection.start || null, selection.end || null]}
                                onChange={([start, end]) =>
                                    onChange({ ...selection, start: start ?? "", end: end ?? "" })
                                }
                            />
                        </Suspense>
                    </div>
                </div>
            )}
            <div aria-live="polite">
                {range === null ? (
                    <Txt tone="danger">
                        Choose both dates in order, through {calendar.today} at the latest.
                    </Txt>
                ) : range?.kind === "all_available" ? (
                    <Txt block>
                        The bank must confirm the start of each account’s archive after sign-in.
                        This may take longer. If the archive is too large, choose a shorter period.
                    </Txt>
                ) : range?.kind === "incremental" ? (
                    <Txt block>
                        Recheck recent verified days and read through today ({calendar.timezone}).
                    </Txt>
                ) : (
                    range && (
                        <Txt block>
                            {range.kind === "next_gap" && "Find the first gap within "}
                            {range.start} — {range.end} inclusive ({calendar.timezone})
                        </Txt>
                    )
                )}
            </div>
            <Txt caption tone="secondary">
                Applies to all linked accounts. The bank may limit history. Standard sync does not
                guarantee a specific range.
            </Txt>
        </>
    );
}
