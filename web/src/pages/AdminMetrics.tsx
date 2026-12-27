export function Counts({
    title,
    entries,
}: {
    title: string;
    entries: { label: string; count: number }[];
}) {
    const rows = entries.filter((row) => row.count > 0);
    return (
        <section>
            <h3>{title}</h3>
            <ul className="admin-logins">
                {rows.length === 0 && <li className="admin-empty">No activity yet</li>}
                {rows.map((row) => (
                    <li key={row.label}>
                        <span>{row.label}</span>
                        <strong>{row.count.toLocaleString("ru-RU")}</strong>
                    </li>
                ))}
            </ul>
        </section>
    );
}

export function Kpi({
    label,
    value,
    sub,
    color,
}: {
    label: string;
    value: string | number;
    sub: string;
    color?: string;
}) {
    return (
        <div className="kpi">
            <div className="kpi__label">{label}</div>
            <div
                className="kpi__value"
                style={color == null || color === "" ? undefined : { color }}
            >
                {value}
            </div>
            {sub !== "" && <div className="kpi__sub">{sub}</div>}
        </div>
    );
}
