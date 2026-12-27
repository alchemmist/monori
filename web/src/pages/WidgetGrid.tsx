import { Fragment, type ReactNode } from "react";
import { fitNumber } from "./widgetCard.js";
type Cards = Record<string, { node: ReactNode }>;
export function WidgetGrid({ metrics, charts }: { metrics: Cards; charts: Cards }) {
    return (
        <>
            <div className="kpi-row">
                {Object.entries(metrics).map(([id, { node }]) => (
                    <Fragment key={id}>{node}</Fragment>
                ))}
            </div>
            <div className="charts-grid">
                {Object.entries(charts).map(([id, { node }]) => (
                    <Fragment key={id}>{node}</Fragment>
                ))}
            </div>
        </>
    );
}
export function Kpi({
    label,
    value,
    sub,
    color,
}: {
    label: string;
    value: string;
    sub: string;
    color?: string;
}) {
    return (
        <div className="card kpi">
            <div className="kpi__label">{label}</div>
            <div
                className="kpi__value"
                style={color == null || color === "" ? undefined : { color }}
            >
                <span className="widget-number" ref={fitNumber}>
                    {value}
                </span>
            </div>
            {sub !== "" && <div className="kpi__sub">{sub}</div>}
        </div>
    );
}
