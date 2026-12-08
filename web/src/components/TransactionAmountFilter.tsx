import { useId, useState } from "react";
import { Button, Popover, RangeSlider, SegmentedControl, TextInput } from "@mantine/core";
import { Sliders } from "@gravity-ui/icons";

export type AmountRange = [number | null, number | null];
export type AmountDirection = "all" | "positive" | "negative";

interface Props {
    bounds: [number, number] | null;
    range: AmountRange;
    direction: AmountDirection;
    onRangeChange: (range: AmountRange) => void;
    onDirectionChange: (direction: AmountDirection) => void;
    count: number;
    total: number;
}

function exactAmount(value: number): string {
    const digits = Math.abs(value).toString().padStart(3, "0");
    return `${value < 0 ? "-" : ""}${digits.slice(0, -2)}.${digits.slice(-2)}`;
}

function parseBound(value: string): number | null {
    const normalized = value.replace(/\s/g, "").replace(",", ".");
    if (!/^-?(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/.test(normalized)) return null;
    const [whole, fraction = ""] = normalized.split(".");
    const result = Number(`${whole}${fraction.padEnd(2, "0")}`);
    return Number.isSafeInteger(result) ? result : null;
}

export default function TransactionAmountFilter({
    bounds,
    range,
    direction,
    onRangeChange,
    onDirectionChange,
    count,
    total,
}: Props) {
    const [draft, setDraft] = useState<[string, string]>(["", ""]);
    const errorId = useId();
    const parsed: AmountRange = [parseBound(draft[0]), parseBound(draft[1])];
    const invalid = draft.some((value, index) => value.trim() !== "" && parsed[index] === null);
    const reversed = parsed[0] !== null && parsed[1] !== null && parsed[0] > parsed[1];
    const error = invalid
        ? "Enter an amount with up to 2 decimal places. Very large amounts are not supported; use a smaller value."
        : reversed
          ? "Minimum must not exceed maximum."
          : null;
    const active = range[0] !== null || range[1] !== null || direction !== "all";
    const summary = [
        direction === "positive" ? "Positive" : direction === "negative" ? "Negative" : "",
        range[0] !== null ? `from ${exactAmount(range[0])}` : "",
        range[1] !== null ? `to ${exactAmount(range[1])}` : "",
    ]
        .filter(Boolean)
        .join(" · ");
    const sliderBounds: [number, number] | null = bounds && [
        Math.min(bounds[0], range[0] ?? bounds[0], range[1] ?? bounds[0]),
        Math.max(bounds[1], range[1] ?? bounds[1], range[0] ?? bounds[1]),
    ];
    const sliderSpan = sliderBounds ? sliderBounds[1] - sliderBounds[0] : 0;
    const sliderStep =
        sliderSpan >= 10_000_000
            ? 10_000
            : sliderSpan >= 1_000_000
              ? 1_000
              : sliderSpan >= 100
                ? 100
                : 1;
    const updateDraft = (next: [string, string]) => {
        setDraft(next);
        const min = parseBound(next[0]);
        const max = parseBound(next[1]);
        if ((next[0].trim() !== "" && min === null) || (next[1].trim() !== "" && max === null))
            return;
        if (min !== null && max !== null && min > max) return;
        onRangeChange([min, max]);
    };
    return (
        <Popover
            position="bottom-start"
            shadow="md"
            width={320}
            withinPortal
            trapFocus
            onOpen={() =>
                setDraft([
                    range[0] === null ? "" : exactAmount(range[0]),
                    range[1] === null ? "" : exactAmount(range[1]),
                ])
            }
        >
            <Popover.Target>
                <Button
                    variant={active ? "light" : "default"}
                    className="tx-amount-filter__button"
                    leftSection={<Sliders width={14} height={14} />}
                    title={summary || "Filter by amount"}
                >
                    {active ? `Amount · ${summary}` : "Amount"}
                </Button>
            </Popover.Target>
            <Popover.Dropdown className="tx-amount-filter">
                <SegmentedControl
                    fullWidth
                    aria-label="Amount sign"
                    value={direction}
                    data={[
                        { value: "all", label: "All" },
                        { value: "positive", label: "Positive" },
                        { value: "negative", label: "Negative" },
                    ]}
                    onChange={onDirectionChange}
                />
                <div className="tx-filter__fields">
                    <TextInput
                        label="From, ₽"
                        aria-label="Minimum amount"
                        placeholder="No minimum"
                        inputMode="decimal"
                        value={draft[0]}
                        onChange={(event) => updateDraft([event.currentTarget.value, draft[1]])}
                        error={Boolean(error)}
                        aria-errormessage={error ? errorId : undefined}
                    />
                    <TextInput
                        label="To, ₽"
                        aria-label="Maximum amount"
                        placeholder="No maximum"
                        inputMode="decimal"
                        value={draft[1]}
                        onChange={(event) => updateDraft([draft[0], event.currentTarget.value])}
                        error={Boolean(error)}
                        aria-errormessage={error ? errorId : undefined}
                    />
                </div>
                {error && (
                    <p id={errorId} className="tx-filter__error" role="alert">
                        {error} The last valid filter is still applied.
                    </p>
                )}
                {sliderBounds && sliderBounds[0] < sliderBounds[1] && (
                    <>
                        <RangeSlider
                            min={sliderBounds[0]}
                            max={sliderBounds[1]}
                            step={sliderStep}
                            minRange={0}
                            thumbSize={20}
                            thumbFromLabel="Minimum amount slider"
                            thumbToLabel="Maximum amount slider"
                            value={[range[0] ?? sliderBounds[0], range[1] ?? sliderBounds[1]]}
                            label={(value) => `${exactAmount(value)} ₽`}
                            {...(sliderBounds[0] < 0 && sliderBounds[1] > 0
                                ? { marks: [{ value: 0, label: "0" }] }
                                : {})}
                            onChange={(value) => {
                                setDraft([exactAmount(value[0]), exactAmount(value[1])]);
                                onRangeChange(value);
                            }}
                        />
                        <div className="tx-amount-filter__scale">
                            <span>{exactAmount(sliderBounds[0])} ₽</span>
                            <span>{exactAmount(sliderBounds[1])} ₽</span>
                        </div>
                    </>
                )}
                <div className="tx-amount-filter__foot">
                    <span>
                        {count} of {total} shown
                    </span>
                    <Button
                        variant="subtle"
                        size="s"
                        disabled={!active && draft.every((value) => value === "")}
                        onClick={() => {
                            setDraft(["", ""]);
                            onRangeChange([null, null]);
                            onDirectionChange("all");
                        }}
                    >
                        Reset amount
                    </Button>
                </div>
            </Popover.Dropdown>
        </Popover>
    );
}
