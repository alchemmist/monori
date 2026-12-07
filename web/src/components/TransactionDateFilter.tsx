import { useState } from "react";
import { Button, Popover, TextInput } from "@mantine/core";
import { DatePicker } from "@mantine/dates";
import { Calendar } from "@gravity-ui/icons";
import { fmtDate } from "../format.js";

export type DateRange = [string | null, string | null];

interface Props {
    value: DateRange;
    onChange: (value: DateRange) => void;
    latestDate: string | undefined;
}

export default function TransactionDateFilter({ value, onChange, latestDate }: Props) {
    const [opened, setOpened] = useState(false);
    const [draft, setDraft] = useState<DateRange>(value);
    const [month, setMonth] = useState<string | undefined>(latestDate);
    const reversed = draft[0] !== null && draft[1] !== null && draft[0] > draft[1];
    const active = value[0] !== null && value[1] !== null;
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
                    variant={active ? "light" : "default"}
                    leftSection={<Calendar width={14} height={14} />}
                    onClick={() => {
                        setDraft(value);
                        setMonth(value[0] ?? latestDate);
                        setOpened(!opened);
                    }}
                >
                    {active ? `${fmtDate(value[0]!)} – ${fmtDate(value[1]!)}` : "Date range"}
                </Button>
            </Popover.Target>
            <Popover.Dropdown className="tx-date-filter">
                <div className="tx-filter__fields">
                    <TextInput
                        type="date"
                        label="From date"
                        value={draft[0] ?? ""}
                        onChange={(event) => {
                            const date = event.currentTarget.value || null;
                            setDraft([date, draft[1]]);
                            if (date !== null) setMonth(date);
                        }}
                    />
                    <TextInput
                        type="date"
                        label="To date"
                        value={draft[1] ?? ""}
                        onChange={(event) =>
                            setDraft([draft[0], event.currentTarget.value || null])
                        }
                    />
                </div>
                <DatePicker
                    type="range"
                    allowSingleDateInRange
                    value={draft}
                    onChange={setDraft}
                    {...(month !== undefined ? { date: month } : {})}
                    onDateChange={setMonth}
                    ariaLabels={{
                        previousMonth: "Previous month",
                        nextMonth: "Next month",
                        monthLevelControl: "Choose month",
                        yearLevelControl: "Choose year",
                    }}
                />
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
                            onChange([null, null]);
                            setOpened(false);
                        }}
                    >
                        Reset dates
                    </Button>
                    <Button
                        size="s"
                        disabled={draft[0] === null || draft[1] === null || reversed}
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
