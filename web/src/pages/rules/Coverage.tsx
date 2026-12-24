import { ArrowRight, Sparkles } from "@gravity-ui/icons";
import type { Transaction } from "../../types.js";
import type { Preview } from "./model.js";
export type Row = Omit<Preview["rows"][number], "tx"> & {
    tx: Pick<Transaction, "id" | "description" | "categoryId" | "amount" | "date">;
};
export const percent = (n: number, total: number) =>
    `${total ? Math.round((n * 100) / total) : 0}%`;
function buckets(rows: Row[], key: (r: Row) => string) {
    const map = new Map<string, Row[]>();
    for (const row of rows) {
        const k = key(row);
        const list = map.get(k) ?? [];
        list.push(row);
        map.set(k, list);
    }
    return [...map].map(([name, list]) => ({
        name,
        list,
        total: list.length,
        count: list.filter((x) => x.category !== null).length,
    }));
}
export function opportunities(rows: Row[]) {
    return buckets(
        rows.filter((r) => r.category === null),
        (r) => r.tx.description.trim().toLowerCase(),
    )
        .filter((x) => x.name.length > 0 && x.name.length <= 100 && x.total > 1)
        .sort((a, b) => b.total - a.total);
}
export function Suggestions({
    rows,
    review,
    limit,
}: {
    rows: Row[];
    review: (text: string, category: number | null) => void;
    limit?: number;
}) {
    const groups = opportunities(rows);
    return (
        <>
            {groups.slice(0, limit).map(({ name, total, list }) => {
                const first = list[0]!.tx;
                const assigned = list.map((x) => x.tx.categoryId).filter((x) => x !== null);
                return (
                    <div className="opportunity" key={name}>
                        <Sparkles />
                        <div>
                            <b>{first.description}</b>
                            <small>
                                {total} uncovered · up to +
                                {((100 * total) / rows.length).toFixed(1)} pp
                            </small>
                        </div>
                        <button
                            onClick={() =>
                                review(
                                    first.description.trim(),
                                    new Set(assigned).size === 1 ? assigned[0]! : null,
                                )
                            }
                        >
                            Review rule
                        </button>
                    </div>
                );
            })}
            {!groups.length && <p>No recurring gaps found.</p>}
        </>
    );
}
export default function Coverage({
    rows,
    review,
    show,
    category,
    busy,
}: {
    rows: Row[];
    review: (text: string, category: number | null) => void;
    show: () => void;
    category: (id: number | null) => string;
    busy: boolean;
}) {
    const missing = rows.filter((x) => x.category === null).length;
    const groups = buckets(rows, (x) => String(x.tx.categoryId)).sort((a, b) => b.total - a.total);
    const months = buckets(rows, (x) => x.tx.date.slice(0, 7))
        .sort((a, b) => a.name.localeCompare(b.name))
        .slice(-8);
    return (
        <div className="coverage-board">
            <section className="coverage-summary">
                <div>
                    <h2>{missing} uncovered transactions</h2>
                    <p>
                        No category prediction, even if you’ve set one manually. Transfers, splits
                        and linked refunds are excluded.
                    </p>
                </div>
                <button className="primary" disabled={!missing || busy} onClick={show}>
                    Show uncovered transactions <ArrowRight />
                </button>
            </section>
            <section className="coverage-panel category-bars">
                <h3>Coverage by category</h3>
                <p>Share of transactions in each current category matched by a rule or keyword.</p>
                {groups.map(({ name, count, total, list }, i) => (
                    <div key={name} className="category-bar">
                        <span>{category(list[0]!.tx.categoryId)}</span>
                        <div className="track">
                            <div
                                style={{
                                    width: percent(count, total),
                                    background: `var(--m-chart-${(i % 12) + 1})`,
                                }}
                            />
                        </div>
                        <b>{percent(count, total)}</b>
                        <small>
                            {count} / {total}
                        </small>
                    </div>
                ))}
            </section>
            <section className="coverage-panel">
                <h3>Coverage by month</h3>
                <p>Current rules applied to past transactions.</p>
                <div className="week-bars">
                    {months.map(({ name, total, count }) => (
                        <div key={name} title={`${name} · ${count} of ${total} covered`}>
                            <b>{percent(count, total)}</b>
                            <div className="track">
                                <div style={{ height: percent(count, total) }} />
                            </div>
                            <small>{name}</small>
                        </div>
                    ))}
                </div>
            </section>
            <section className="coverage-panel">
                <h3>Where to improve</h3>
                <p>Recurring descriptions without a category prediction.</p>
                <Suggestions rows={rows} review={review} limit={3} />
            </section>
        </div>
    );
}
