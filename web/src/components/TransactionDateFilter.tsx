import { lazy, Suspense, useState } from "react";
import { Button, Popover, TextInput } from "@mantine/core";
import dayjs from "dayjs";
import { Calendar } from "@gravity-ui/icons";
import { fmtDate } from "../format.js";

function CalendarUnavailable() {
    return (
        <div role="alert">
            <p>Calendar could not load. You can still enter the dates above.</p>
            <Button variant="default" onClick={() => globalThis.location.reload()}>
                Reload page
            </Button>
        </div>
    );
}

const TransactionCalendar = lazy(() =>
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
    const [draft, setDraft] = useState<[string, string]>(value ?? ["", ""]);
    const [month, setMonth] = useState("");
    const reversed = draft[1] !== "" && draft[0] > draft[1];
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
                        setDraft(value ?? ["", ""]);
                        setMonth(value?.[0] ?? latestDate ?? dayjs().format("YYYY-MM-DD"));
                        setOpened(!opened);
                    }}
                >
                    {value !== null ? `${fmtDate(value[0])} – ${fmtDate(value[1])}` : "Date range"}
                </Button>
            </Popover.Target>
            <Popover.Dropdown className="tx-date-filter">
                <div className="tx-filter__fields">
                    <TextInput
                        type="date"
                        label="From date"
                        value={draft[0]}
                        onChange={(event) => {
                            const date = event.currentTarget.value;
                            setDraft([date, draft[1]]);
                            if (date !== "") setMonth(date);
                        }}
                    />
                    <TextInput
                        type="date"
                        label="To date"
                        value={draft[1]}
                        onChange={(event) => {
                            const date = event.currentTarget.value;
                            setDraft([draft[0], date]);
                            if (date !== "") setMonth(date);
                        }}
                    />
                </div>
                <Suspense fallback={<div role="status">Loading calendar…</div>}>
                    <TransactionCalendar
                        allowSingleDateInRange
                        value={[draft[0] || null, draft[1] || null]}
                        onChange={([start, end]) => setDraft([start ?? "", end ?? ""])}
                        date={month}
                        onDateChange={setMonth}
                        ariaLabels={{
                            previousMonth: "Previous month",
                            nextMonth: "Next month",
                            monthLevelControl: "Choose month",
                            yearLevelControl: "Choose year",
                        }}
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
                        disabled={draft[0] === "" || draft[1] === "" || reversed}
                        onClick={() => {
                            onChange(draft);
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
