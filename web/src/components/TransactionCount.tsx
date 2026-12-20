import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import ProgressRing from "../ui/ProgressRing.jsx";

interface Props {
    count: number;
    rows: number;
    progress: { loaded: number; total: number } | null;
    message: string | null;
    live: boolean;
    children: ReactNode;
}

// Only this small subtree ticks. Never extrapolate past rows already received.
export default function TransactionCount({
    count,
    rows,
    progress,
    message,
    live,
    children,
}: Props) {
    const loaded = progress?.loaded ?? rows;
    const total = progress?.total ?? rows;
    const active = progress !== null;
    const [frame, setFrame] = useState({ count, loaded });
    const current = useRef(frame);
    const previous = useRef({ active, rows, count });
    useLayoutEffect(() => {
        const before = previous.current;
        previous.current = { active, rows, count };
        const from = current.current;
        const paint = (value: typeof frame) => {
            current.current = value;
            setFrame(value);
        };
        if (count === from.count && loaded === from.loaded) return;
        if (
            (!before.active && !active) ||
            loaded < from.loaded ||
            count < from.count ||
            (rows === before.rows && count !== before.count) ||
            window.matchMedia("(prefers-reduced-motion: reduce)").matches
        ) {
            paint({ count, loaded });
            return;
        }
        let last = performance.now();
        let elapsed = 0;
        let id: number;
        const tick = (now: number) => {
            elapsed += Math.min(50, Math.max(0, now - last));
            last = now;
            const fraction = Math.min(1, elapsed / 360);
            paint({
                count: from.count + Math.floor((count - from.count) * fraction),
                loaded: from.loaded + Math.floor((loaded - from.loaded) * fraction),
            });
            if (fraction < 1) id = requestAnimationFrame(tick);
        };
        id = requestAnimationFrame(tick);
        return () => cancelAnimationFrame(id);
    }, [active, count, loaded, rows]);
    return (
        <div className="tx-count">
            <span aria-live={live ? "polite" : undefined}>
                {message ?? `${frame.count} transactions`}
            </span>
            {children}
            {(active || frame.loaded < loaded) && (
                <ProgressRing
                    value={total ? frame.loaded / total : 0}
                    label={`Loading older transactions: ${loaded} of ${total}`}
                />
            )}
        </div>
    );
}
