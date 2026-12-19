import { useId, useRef } from "react";

interface AllocationBarProps {
    amounts: number[];
    total: number;
    colors: string[];
    onChange: (amounts: number[]) => void;
}

export default function AllocationBar({ amounts, total, colors, onChange }: AllocationBarProps) {
    const hintId = useId();
    const groupDrag = useRef<{
        pointerId: number;
        x: number;
        scale: number;
        delta: number;
        amounts: number[];
    } | null>(null);
    const stopDrag = () => {
        groupDrag.current = null;
    };
    const boundaries = amounts
        .slice(0, -1)
        .map((_, index) => amounts.slice(0, index + 1).reduce((sum, amount) => sum + amount, 0));
    const stops = amounts.reduce(
        (result, amount, index) => {
            const from = result.position;
            const to = from + (amount / total) * 100;
            const color = colors[index % colors.length];
            result.colors.push(`${color} ${from}%`, `${color} ${to}%`);
            result.position = to;
            return result;
        },
        { colors: [] as string[], position: 0 },
    );

    const moveBoundary = (index: number, value: number) => {
        const previous = index === 0 ? 0 : boundaries[index - 1]!;
        const next = index === boundaries.length - 1 ? total : boundaries[index + 1]!;
        const boundary = Math.max(previous + 1, Math.min(next - 1, value));
        const nextAmounts = [...amounts];
        nextAmounts[index] = boundary - previous;
        nextAmounts[index + 1] = next - boundary;
        onChange(nextAmounts);
    };

    return (
        <>
            <div
                className="split-allocation"
                style={{ background: `linear-gradient(90deg, ${stops.colors.join(", ")})` }}
            >
                {boundaries.map((boundary, index) => (
                    <input
                        key={index}
                        className="split-allocation__range"
                        type="range"
                        aria-label={`Boundary between parts ${index + 1} and ${index + 2}`}
                        aria-describedby={boundaries.length > 1 ? hintId : undefined}
                        onPointerDown={(event) => {
                            if (!event.shiftKey || event.button !== 0 || boundaries.length < 2)
                                return;
                            const input = event.currentTarget;
                            // The thumb is square and travels one thumb width less than the track.
                            const { width, height } = input.getBoundingClientRect();
                            if (width <= height) return;
                            event.preventDefault();
                            input.focus();
                            input.setPointerCapture(event.pointerId);
                            groupDrag.current = {
                                pointerId: event.pointerId,
                                x: event.clientX,
                                delta: 0,
                                scale: (total - 2) / (width - height),
                                amounts,
                            };
                        }}
                        onPointerMove={(event) => {
                            const start = groupDrag.current;
                            if (!start || start.pointerId !== event.pointerId) return;
                            // A common offset only changes the two outside shares.
                            const last = start.amounts.length - 1;
                            const distance = Math.round((event.clientX - start.x) * start.scale);
                            const delta = Math.max(
                                1 - start.amounts[0]!,
                                Math.min(start.amounts[last]! - 1, distance),
                            );
                            if (delta === start.delta) return;
                            start.delta = delta;
                            const shifted = [...start.amounts];
                            shifted[0] = shifted[0]! + delta;
                            shifted[last] = shifted[last]! - delta;
                            onChange(shifted);
                        }}
                        onPointerUp={stopDrag}
                        onPointerCancel={stopDrag}
                        onLostPointerCapture={stopDrag}
                        onBlur={stopDrag}
                        min={1}
                        max={total - 1}
                        step={1}
                        value={boundary}
                        onChange={(event) => moveBoundary(index, Number(event.target.value))}
                    />
                ))}
            </div>
            {boundaries.length > 1 && (
                <p id={hintId} className="split-allocation__hint">
                    Hold Shift while dragging to move all dividers together.
                </p>
            )}
        </>
    );
}
