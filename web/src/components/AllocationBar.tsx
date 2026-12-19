import { allocation } from "../engine/splitAmounts.js";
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
    const { stops } = allocation(amounts);
    const boundaries = stops.slice(0, -1);
    const gradient = stops.map((end, index) => {
        const from = stops[index - 1] ?? 0;
        return `${colors[index % colors.length]} ${(from / total) * 100}% ${(end / total) * 100}%`;
    });

    const moveBoundary = (index: number, value: number) =>
        onChange(allocation(amounts, { boundary: [index, value] }).parts);

    return (
        <>
            <div
                className="split-allocation"
                style={{ background: `linear-gradient(90deg, ${gradient.join(", ")})` }}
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
                            const shift = Math.round((event.clientX - start.x) * start.scale);
                            const { delta, parts } = allocation(start.amounts, { shift });
                            if (delta === start.delta) return;
                            start.delta = delta;
                            onChange(parts);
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
