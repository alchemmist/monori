import { useId, useRef, useState } from "react";
import {
    Button,
    Group,
    Popover,
    SegmentedControl,
    RangeSlider,
    Text,
    TextInput,
} from "@mantine/core";
import { CircleInfo, Calculator } from "@gravity-ui/icons";

export type AmountRange = [number | null, number | null];

interface Props {
    bounds: [number, number] | null;
    range: AmountRange;
    onRangeChange: (range: AmountRange) => void;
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
    onRangeChange,
    count,
    total,
}: Props) {
    const [draft, setDraft] = useState<[string, string]>(["", ""]);
    const [exact, setExact] = useState(range[0] !== null && range[0] === range[1]);
    const drag = useRef<{
        index: 0 | 1;
        x: number;
        width: number;
        range: [number, number];
        bounds: [number, number];
        step: number;
    } | null>(null);
    const errorId = useId();
    const parsed: AmountRange = [parseBound(draft[0]), parseBound(draft[1])];
    const invalid = draft.some((value, index) => value.trim() !== "" && parsed[index] === null);
    function inputError() {
        const reversed = parsed[0] !== null && parsed[1] !== null && parsed[0] > parsed[1];
        const error = invalid
            ? "Enter an amount with up to 2 decimal places. Very large amounts are not supported; use a smaller value."
            : reversed
              ? "Minimum must not exceed maximum."
              : null;

        return { error };
    }

    const { error } = inputError();
    const active = range[0] !== null || range[1] !== null;
    function sliderScale() {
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

        return { sliderBounds, sliderStep };
    }

    const { sliderBounds, sliderStep } = sliderScale();
    const applyRange = (next: AmountRange) => {
        setExact(false);
        setDraft([
            next[0] === null ? "" : exactAmount(next[0]),
            next[1] === null ? "" : exactAmount(next[1]),
        ]);
        onRangeChange(next);
    };
    const stopDrag = () => {
        drag.current = null;
    };
    const updateDraft = (next: [string, string]) => {
        setDraft(next);
        const min = parseBound(next[0]);
        const max = parseBound(next[1]);
        if ((next[0].trim() !== "" && min === null) || (next[1].trim() !== "" && max === null))
            return;
        if (min !== null && max !== null && min > max) return;
        onRangeChange([min, max]);
    };
    function renderSlider() {
        return (
            !exact &&
            sliderBounds &&
            sliderBounds[0] < sliderBounds[1] && (
                <>
                    <RangeSlider
                        min={sliderBounds[0]}
                        max={sliderBounds[1]}
                        step={sliderStep}
                        minRange={0}
                        pushOnOverlap={false}
                        thumbSize={20}
                        thumbFromLabel="Minimum amount slider"
                        thumbToLabel="Maximum amount slider"
                        thumbProps={(index) => ({
                            "aria-describedby": `${errorId}-shift`,
                            onPointerDownCapture: (event) => {
                                if (!event.shiftKey || event.button !== 0) return;
                                const width =
                                    event.currentTarget.parentElement!.getBoundingClientRect()
                                        .width;
                                event.preventDefault();
                                event.currentTarget.focus();
                                event.currentTarget.setPointerCapture(event.pointerId);
                                drag.current = {
                                    index,
                                    x: event.clientX,
                                    width,
                                    range: [
                                        range[0] ?? sliderBounds[0],
                                        range[1] ?? sliderBounds[1],
                                    ],
                                    bounds: sliderBounds,
                                    step: sliderStep,
                                };
                            },
                            onPointerMove: (event) => {
                                const start = drag.current;
                                if (!start) return;
                                const offset =
                                    ((event.clientX - start.x) / start.width) *
                                    (start.bounds[1] - start.bounds[0]);
                                const distance = start.index === 0 ? offset : -offset;
                                const delta = Math.max(
                                    -Math.min(
                                        start.range[0] - start.bounds[0],
                                        start.bounds[1] - start.range[1],
                                    ),
                                    Math.min(
                                        Number(
                                            (BigInt(start.range[1]) - BigInt(start.range[0])) / 2n,
                                        ),
                                        Math.round(distance / start.step) * start.step,
                                    ),
                                );
                                applyRange([start.range[0] + delta, start.range[1] - delta]);
                            },
                            onPointerUp: stopDrag,
                            onPointerCancel: stopDrag,
                            onLostPointerCapture: stopDrag,
                        })}
                        value={[range[0] ?? sliderBounds[0], range[1] ?? sliderBounds[1]]}
                        label={(value) => `${exactAmount(value)} ₽`}
                        {...(sliderBounds[0] < 0 && sliderBounds[1] > 0
                            ? { marks: [{ value: 0, label: "0" }] }
                            : {})}
                        onChange={applyRange}
                    />
                    <div className="tx-amount-filter__scale">
                        <span>{exactAmount(sliderBounds[0])} ₽</span>
                        <span>{exactAmount(sliderBounds[1])} ₽</span>
                    </div>
                    <Text
                        id={`${errorId}-shift`}
                        size="xs"
                        c="var(--m-text-faint)"
                        style={{ display: "flex", alignItems: "flex-start", gap: 6 }}
                    >
                        <CircleInfo
                            width={14}
                            height={14}
                            aria-hidden="true"
                            style={{ flexShrink: 0, marginTop: "calc(0.5lh - 7px)" }}
                        />
                        Hold Shift while dragging to resize around the midpoint.
                    </Text>
                </>
            )
        );
    }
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
                    leftSection={<Calculator width={14} height={14} />}
                    title="Filter by amount"
                >
                    Amount
                </Button>
            </Popover.Target>
            <Popover.Dropdown className="tx-amount-filter">
                <Group grow gap={4} aria-label="Amount presets">
                    <Button size="s" variant="default" onClick={() => applyRange([null, null])}>
                        All
                    </Button>
                    <Button
                        size="s"
                        variant="default"
                        onClick={() => applyRange([0, Math.max(0, bounds?.[1] ?? 0)])}
                    >
                        Positive
                    </Button>
                    <Button
                        size="s"
                        variant="default"
                        onClick={() => applyRange([Math.min(0, bounds?.[0] ?? 0), 0])}
                    >
                        Negative
                    </Button>
                </Group>
                <SegmentedControl
                    fullWidth
                    mt="sm"
                    data={["Range", "Exact"]}
                    value={exact ? "Exact" : "Range"}
                    onChange={(mode) => {
                        setExact(mode === "Exact");
                        if (mode === "Exact") {
                            const applied = range[0] ?? range[1];
                            const value = invalid
                                ? applied === null
                                    ? ""
                                    : exactAmount(applied)
                                : draft[0] || draft[1];
                            updateDraft([value, value]);
                        }
                    }}
                />
                {exact ? (
                    <TextInput
                        my="sm"
                        label="Exact amount, ₽"
                        aria-label="Exact amount"
                        autoFocus
                        inputMode="decimal"
                        placeholder="0.00"
                        value={draft[0]}
                        onChange={({ currentTarget: { value } }) => updateDraft([value, value])}
                        error={Boolean(error)}
                        aria-errormessage={error != null ? errorId : undefined}
                    />
                ) : (
                    <div className="tx-filter__fields">
                        <TextInput
                            label="From, ₽"
                            aria-label="Minimum amount"
                            placeholder="No minimum"
                            inputMode="decimal"
                            value={draft[0]}
                            onChange={(event) => updateDraft([event.currentTarget.value, draft[1]])}
                            error={Boolean(error)}
                            aria-errormessage={error != null ? errorId : undefined}
                        />
                        <TextInput
                            label="To, ₽"
                            aria-label="Maximum amount"
                            placeholder="No maximum"
                            inputMode="decimal"
                            value={draft[1]}
                            onChange={(event) => updateDraft([draft[0], event.currentTarget.value])}
                            error={Boolean(error)}
                            aria-errormessage={error != null ? errorId : undefined}
                        />
                    </div>
                )}
                {error != null && (
                    <p id={errorId} className="tx-filter__error" role="alert">
                        {error} The last valid filter is still applied.
                    </p>
                )}
                {renderSlider()}
                <div className="tx-amount-filter__foot">
                    <span>
                        {count} of {total} shown
                    </span>
                </div>
            </Popover.Dropdown>
        </Popover>
    );
}
