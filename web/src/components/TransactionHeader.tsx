import {
    ArrowUpArrowDown,
    BarsAscendingAlignLeftArrowUp,
    BarsDescendingAlignLeftArrowDown,
} from "@gravity-ui/icons";
import type { LedgerSort } from "../engine/transfers.js";
import { useLayoutEffect, useRef, useState } from "react";

const selectionWidth = 36;
const columns = [
    { label: "Date", width: 128, min: 122 },
    { label: "Description", width: undefined, min: 100 },
    { label: "Amount", width: 128, min: 96 },
    { label: "Currency", width: 96, min: 84 },
    { label: "Card", width: 78, min: 66 },
    { label: "Bank category", width: 144, min: 130 },
    { label: "Account", width: 132, min: 96 },
    { label: "Category", width: 146, min: 98 },
    { label: "Comment", width: 166, min: 112 },
];
const minimum = columns.reduce((total, column) => total + column.min, 0);
const fixedWidth = columns.reduce((total, column) => total + (column.width ?? 0), 0);
const storageKey = "monori.transactions.columnShares.v1";

function loadShares(): number[] | null {
    try {
        const saved: unknown = JSON.parse(localStorage.getItem(storageKey) ?? "null");
        if (
            Array.isArray(saved) &&
            saved.length === columns.length &&
            saved.every((n: unknown): n is number => typeof n === "number" && n >= 0) &&
            saved.reduce((sum: number, n: number) => sum + n, 0).toFixed(5) === "1.00000"
        )
            return saved;
    } catch {
        // Storage may be disabled or contain malformed data.
    }
    return null;
}

// Share only the space above each minimum, so resizing the viewport cannot hide a column.
function resize(widths: number[], index: number, delta: number) {
    const extra = widths.map((width, i) => Math.max(0, width - columns[i]!.min));
    const shift = Math.max(-extra[index - 1]!, Math.min(delta, extra[index]!));
    extra[index - 1] = extra[index - 1]! + shift;
    extra[index] = extra[index]! - shift;
    const total = extra.reduce((sum, n) => sum + n, 0);
    return extra.map((n) => n / total);
}

export default function TransactionHeader({
    sort,
    onSort,
    selection,
}: {
    selection?: React.ReactNode;
    sort: LedgerSort;
    onSort: (sort: LedgerSort) => void;
}) {
    const [shares, setShares] = useState(loadShares);
    const row = useRef<HTMLTableRowElement>(null);
    const drag = useRef<{
        x: number;
        widths: number[];
        original: number[] | null;
        pointer: number;
    } | null>(null);
    const [available, setAvailable] = useState(0);
    useLayoutEffect(() => {
        const header = row.current!;
        const update = () => setAvailable(header.clientWidth - selectionWidth - minimum);
        update();
        const observer = new ResizeObserver(update);
        observer.observe(header);
        return () => observer.disconnect();
    }, []);
    const tableWidth = minimum + available;
    const custom = shares && available > 0 ? shares : null;
    const widths = columns.map((column, i) =>
        custom ? column.min + available * custom[i]! : (column.width ?? tableWidth - fixedWidth),
    );
    const measure = () =>
        Array.from(row.current!.cells)
            .slice(1)
            .map((cell) => cell.getBoundingClientRect().width);
    function save(next: number[] | null) {
        setShares(next);
        try {
            if (next) localStorage.setItem(storageKey, JSON.stringify(next));
            else localStorage.removeItem(storageKey);
        } catch {
            // Keep the new widths for this session even without persistent storage.
        }
    }
    return (
        <thead>
            <tr ref={row}>
                <th className="tx-selection" style={{ width: selectionWidth }}>
                    {selection}
                </th>
                {columns.map(({ label, width }, i) => {
                    const direction = sort?.column === label ? sort.direction : undefined;
                    const Icon =
                        direction === "ascending"
                            ? BarsAscendingAlignLeftArrowUp
                            : direction === "descending"
                              ? BarsDescendingAlignLeftArrowDown
                              : ArrowUpArrowDown;
                    return (
                        <th
                            key={label}
                            aria-sort={direction}
                            style={{
                                textAlign: label === "Amount" ? "right" : "left",
                                width: custom
                                    ? `${(widths[i]! / (tableWidth + selectionWidth)) * 100}%`
                                    : width,
                            }}
                        >
                            {label}
                            {(label === "Date" || label === "Amount") && (
                                <button
                                    type="button"
                                    className={`tx-sort tx-sort_${label.toLowerCase()}`}
                                    aria-label={
                                        direction === "descending"
                                            ? `Clear ${label} sort`
                                            : `Sort ${label} ${direction === "ascending" ? "descending" : "ascending"}`
                                    }
                                    onClick={() =>
                                        onSort(
                                            direction === "descending"
                                                ? null
                                                : {
                                                      column: label,
                                                      direction:
                                                          direction === "ascending"
                                                              ? "descending"
                                                              : "ascending",
                                                  },
                                        )
                                    }
                                >
                                    <Icon width={14} height={14} />
                                </button>
                            )}
                            {i > 0 && (
                                <span
                                    className="tx-resizer"
                                    role="separator"
                                    aria-orientation="vertical"
                                    aria-valuemin={columns[i - 1]!.min}
                                    aria-valuenow={Math.round(widths[i - 1]!)}
                                    aria-valuemax={Math.round(
                                        widths[i - 1]! + widths[i]! - columns[i]!.min,
                                    )}
                                    aria-label={`Resize ${columns[i - 1]!.label} and ${label}`}
                                    tabIndex={0}
                                    onPointerDown={(e) => {
                                        if (e.button !== 0 || drag.current) return;
                                        e.currentTarget.setPointerCapture(e.pointerId);
                                        drag.current = {
                                            x: e.clientX,
                                            widths: measure(),
                                            original: shares,
                                            pointer: e.pointerId,
                                        };
                                    }}
                                    onPointerMove={(e) => {
                                        const start = drag.current;
                                        if (start?.pointer === e.pointerId)
                                            setShares(resize(start.widths, i, e.clientX - start.x));
                                    }}
                                    onPointerUp={(e) => {
                                        const start = drag.current;
                                        if (start?.pointer !== e.pointerId) return;
                                        drag.current = null;
                                        save(
                                            e.clientX === start.x
                                                ? start.original
                                                : resize(start.widths, i, e.clientX - start.x),
                                        );
                                    }}
                                    onLostPointerCapture={(e) => {
                                        if (drag.current?.pointer === e.pointerId) {
                                            setShares(drag.current.original);
                                            drag.current = null;
                                        }
                                    }}
                                    onDoubleClick={() => save(null)}
                                    onKeyDown={(e) => {
                                        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
                                        e.preventDefault();
                                        save(resize(measure(), i, e.key === "ArrowLeft" ? -8 : 8));
                                    }}
                                />
                            )}
                        </th>
                    );
                })}
            </tr>
        </thead>
    );
}
