import { useCallback, useEffect, useState, type MouseEvent } from "react";
import { AnnouncementComposer } from "./AnnouncementComposer.js";
import { Magnifier } from "@gravity-ui/icons";
import { Button, Group, TextInput } from "@mantine/core";
import { api } from "../api.js";
import { money, normalizeKop } from "../format.js";
import { showToast } from "../ui/notify.js";
import { useStore } from "../store.js";
import "./dashboard.css";
import "./admin.css";
import type {
    AdminActivity,
    AdminConnectionSummary,
    AdminOverview,
    AdminUserDetail,
    AdminUserSummary,
    Id,
} from "../types.js";

const fmtDt = (s: string | null | undefined) =>
    s == null || s === "" ? "—" : s.slice(0, 16).replace("T", " ");
const fmtDate = (s: string | null | undefined) => (s == null || s === "" ? "—" : s.slice(0, 10));

const fmtBytes = (n: number | null | undefined) => {
    if (n == null) return "—";
    let v = n;
    for (const unit of ["B", "KB", "MB", "GB"]) {
        if (v < 1024 || unit === "GB") return `${v >= 100 ? Math.round(v) : v.toFixed(1)} ${unit}`;
        v /= 1024;
    }
    return `${v.toFixed(1)} GB`;
};

export default function AdminPage() {
    const [query, setQuery] = useState("");
    const [overview, setOverview] = useState<AdminOverview | null>(null);
    const [users, setUsers] = useState<AdminUserSummary[] | null>(null);
    const [activity, setActivity] = useState<AdminActivity | null>(null);
    const [detail, setDetail] = useState<AdminUserDetail | null>(null);
    const [error, setError] = useState<string | null>(null);

    const reload = useCallback(() => {
        Promise.all([api.adminOverview(), api.adminUsers(), api.adminActivity()])
            .then(([o, u, a]) => {
                setOverview(o);
                setUsers(u);
                setActivity(a);
            })
            .catch((e) => setError(String(e)));
    }, []);

    useEffect(() => {
        reload();
    }, [reload]);

    // persistent tabs signal admin-data mutations through the store instead of
    // holding a callback into this (possibly unmounted) page
    const openTab = useStore((s) => s.openTab);
    const adminTick = useStore((s) => s.adminTick);
    useEffect(() => {
        if (adminTick === 0) return;
        reload();
        setDetail((d) => {
            if (d != null) {
                api.adminUserDetail(d.user.id)
                    .then(setDetail)
                    .catch(() => setDetail(null));
            }
            return d;
        });
    }, [adminTick, reload]);

    const openDetail = (id: Id) => {
        if (detail?.user.id === id) {
            setDetail(null);
            return;
        }
        api.adminUserDetail(id)
            .then(setDetail)
            .catch((e) =>
                showToast({ title: "Failed to load user", content: String(e), theme: "danger" }),
            );
    };

    if (error != null && error !== "")
        return <div className="admin-error">Failed to load admin data: {error}</div>;
    if (overview == null || users == null || activity == null) return null;

    const matching = users.filter((user) =>
        user.email.toLowerCase().includes(query.trim().toLowerCase()),
    );
    return (
        <div className="fade-in admin-page">
            <div className="admin-page__head">
                <h1 className="page-title">Admin</h1>
                <Group gap="xs">
                    <AnnouncementComposer users={users.length} />
                    <Button
                        size="xs"
                        variant="subtle"
                        onClick={() => openTab("admin-sql", {}, "admin-sql")}
                    >
                        SQL console
                    </Button>
                </Group>
            </div>

            <div className="card admin-kpis">
                <Kpi
                    label="Users"
                    value={overview.totals.users}
                    sub={`+${overview.newUsers30d} in 30 days`}
                />
                <Kpi
                    label="Active users"
                    value={overview.activeUsers7d}
                    color="var(--m-income)"
                    sub="last 7 days"
                />
                <Kpi label="New users" value={overview.newUsers7d} sub="last 7 days" />
                <Kpi
                    label="Transactions"
                    value={overview.totals.transactions.toLocaleString("ru-RU")}
                    sub="all users"
                />
                <Kpi label="Accounts" value={overview.totals.accounts} sub="all users" />
                <Kpi label="Bank connections" value={overview.totals.connections} sub="all users" />
                <Kpi label="Database" value={fmtBytes(overview.dbSizeBytes)} sub="on disk" />
            </div>

            <div className="card admin-users">
                <div className="chart-card__head">
                    <div className="chart-card__title">Users</div>
                    <TextInput
                        size="xs"
                        aria-label="Search users by email"
                        placeholder="Search by email"
                        leftSection={<Magnifier width={14} height={14} />}
                        type="search"
                        value={query}
                        onChange={(event) => setQuery(event.currentTarget.value)}
                    />
                </div>
                <div className="admin-table-wrap">
                    <table className="admin-table">
                        <thead>
                            <tr>
                                <th>Email</th>
                                <th>Registered</th>
                                <th>Last login</th>
                                <th className="num">Accounts</th>
                                <th className="num">Transactions</th>
                                <th>Last transaction</th>
                                <th className="num">Budgets</th>
                                <th>Bank sync</th>
                                <th />
                            </tr>
                        </thead>
                        <tbody>
                            {matching.map((u) => (
                                <UserRow
                                    key={u.id}
                                    user={u}
                                    open={detail?.user.id === u.id}
                                    onOpen={() => openDetail(u.id)}
                                    onDeleted={() => {
                                        setDetail(null);
                                        reload();
                                    }}
                                />
                            ))}
                        </tbody>
                    </table>
                </div>
                {matching.length === 0 && <p className="admin-empty">No matching users</p>}
                {detail && matching.some((u) => u.id === detail.user.id) && (
                    <UserDetail detail={detail} />
                )}
            </div>
            <div className="admin-activity">
                <details className="card admin-stats">
                    <summary>Activity breakdown</summary>
                    <div className="admin-breakdown">
                        <Counts
                            title="Registrations by month"
                            entries={overview.registrations
                                .map((r) => ({ label: r.month, count: r.count }))
                                .reverse()}
                        />
                        <Counts
                            title="Daily API requests · 30 days"
                            entries={activity.daily
                                .map((r) => ({ label: r.day, count: r.count }))
                                .reverse()}
                        />
                        <Counts
                            title="Feature usage · 30 days"
                            entries={activity.features.map((r) => ({
                                label: r.feature,
                                count: r.count,
                            }))}
                        />
                    </div>
                </details>
                <details className="card admin-stats">
                    <summary>Recent logins</summary>
                    <ul className="admin-logins">
                        {activity.recentLogins.slice(0, 12).map((l, i) => (
                            <li key={i}>
                                <span>{l.email}</span>
                                <span className="num">{fmtDt(l.at)}</span>
                            </li>
                        ))}
                        {activity.recentLogins.length === 0 && (
                            <li className="admin-empty">No logins yet</li>
                        )}
                    </ul>
                </details>
            </div>
        </div>
    );
}

function Counts({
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

function Kpi({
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

function SyncBadge({ connection }: { connection?: AdminConnectionSummary | null }) {
    if (connection == null) return <span className="admin-muted">—</span>;
    const tone =
        connection.status === "connected"
            ? "var(--m-income)"
            : connection.status === "error"
              ? "var(--m-expense)"
              : "var(--m-warning)";
    return (
        <span className="admin-sync" title={connection.lastError ?? undefined}>
            <span className="admin-sync__dot" style={{ background: tone }} />
            {connection.status}
            {connection.lastSync != null && connection.lastSync !== "" && (
                <span className="admin-muted"> · {fmtDate(connection.lastSync)}</span>
            )}
        </span>
    );
}

function UserRow({
    user,
    open,
    onOpen,
    onDeleted,
}: {
    user: AdminUserSummary;
    open: boolean;
    onOpen: () => void;
    onDeleted: () => void;
}) {
    const [arming, setArming] = useState(false);
    const [busy, setBusy] = useState(false);

    const remove = async (e: MouseEvent<HTMLButtonElement>) => {
        e.stopPropagation();
        if (!arming) {
            setArming(true);
            return;
        }
        setBusy(true);
        const session = localStorage.getItem("monori_token");
        try {
            await api.adminDeleteUser(user.id);
            if (session !== localStorage.getItem("monori_token")) return;
            useStore.getState().closeTabByKey(`admin-tx:${user.id}`);
            showToast({ title: "User deleted", content: user.email, theme: "success" });
            onDeleted();
        } catch (err) {
            if (session !== localStorage.getItem("monori_token")) return;
            showToast({ title: "Delete failed", content: String(err), theme: "danger" });
        } finally {
            setBusy(false);
            setArming(false);
        }
    };

    return (
        <tr
            className={open ? "admin-row_open" : undefined}
            onClick={onOpen}
            onMouseLeave={() => setArming(false)}
        >
            <td>
                {user.email}
                {user.isAdmin === true && <span className="admin-badge">admin</span>}
            </td>
            <td className="num">{fmtDate(user.createdAt)}</td>
            <td className="num">{fmtDt(user.lastLogin)}</td>
            <td className="num">{user.accounts}</td>
            <td className="num">{user.transactions.toLocaleString("ru-RU")}</td>
            <td className="num">{fmtDate(user.lastTransaction)}</td>
            <td className="num">{user.budgets}</td>
            <td>
                <SyncBadge
                    {...(user.connection === undefined ? {} : { connection: user.connection })}
                />
            </td>
            <td className="admin-actions">
                {user.isAdmin !== true && (
                    <Button
                        size="xs"
                        variant="subtle"
                        color="var(--m-expense)"
                        loading={busy}
                        onClick={(event) => void remove(event)}
                    >
                        {arming ? "Sure?" : "Delete"}
                    </Button>
                )}
            </td>
        </tr>
    );
}

const TX_PREVIEW = 5;

function UserDetail({ detail }: { detail: AdminUserDetail }) {
    const openTab = useStore((s) => s.openTab);
    const openFull = async () => {
        // open the tab inside the click gesture so it is not popup-blocked, then
        // point it at a plain-text blob of one JSON transaction per line
        const w = window.open("", "_blank", "noopener");
        try {
            // the endpoint is paged (capped server-side); walk offset until a
            // short page signals the end so a heavy history still loads in full
            const PAGE = 1000;
            const rows = [];
            for (let offset = 0; ; offset += PAGE) {
                const page = await api.adminUserTransactions(detail.user.id, {
                    limit: PAGE,
                    offset,
                });
                rows.push(...page);
                if (page.length < PAGE) break;
            }
            const text = rows.map((r) => JSON.stringify(r)).join("\n");
            const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
            if (w) w.location = url;
            setTimeout(() => URL.revokeObjectURL(url), 60000);
        } catch (e) {
            if (w) w.close();
            showToast({
                title: "Failed to load transactions",
                content: String(e),
                theme: "danger",
            });
        }
    };

    return (
        <div className="admin-detail">
            <div className="admin-detail__col">
                <div className="admin-detail__title">Accounts</div>
                <ul className="admin-logins">
                    {detail.accounts.map((a) => (
                        <li key={a.id}>
                            <span>
                                {a.name}
                                <span className="admin-muted"> · {a.transactions} tx</span>
                            </span>
                            <span className="num">{money(a.balance, a.currency)}</span>
                        </li>
                    ))}
                    {detail.accounts.length === 0 && <li className="admin-empty">No accounts</li>}
                </ul>
                <div className="admin-detail__title">Feature usage</div>
                <ul className="admin-logins">
                    {detail.featureUsage.map((f) => (
                        <li key={f.feature}>
                            <span>{f.feature}</span>
                            <span className="num">{f.count.toLocaleString("ru-RU")}</span>
                        </li>
                    ))}
                    {detail.featureUsage.length === 0 && (
                        <li className="admin-empty">No API activity</li>
                    )}
                </ul>
                <div className="admin-detail__title">Recent logins</div>
                <ul className="admin-logins">
                    {detail.recentLogins.slice(0, 8).map((at, i) => (
                        <li key={i}>
                            <span className="num">{fmtDt(at)}</span>
                        </li>
                    ))}
                    {detail.recentLogins.length === 0 && (
                        <li className="admin-empty">Never logged in</li>
                    )}
                </ul>
            </div>
            <div className="admin-detail__col admin-detail__col_wide">
                <div className="admin-detail__title admin-detail__head">
                    <span>Recent transactions</span>
                    <span className="admin-detail__actions">
                        {detail.recentTransactions.length > 0 && (
                            <Button size="xs" variant="subtle" onClick={() => void openFull()}>
                                Full
                            </Button>
                        )}
                        <Button
                            size="xs"
                            variant="subtle"
                            onClick={() =>
                                openTab(
                                    "admin-tx",
                                    { user: detail.user },
                                    `admin-tx:${detail.user.id}`,
                                )
                            }
                        >
                            Manage
                        </Button>
                    </span>
                </div>
                <table className="admin-table admin-table_compact">
                    <tbody>
                        {detail.recentTransactions.slice(0, TX_PREVIEW).map((t) => (
                            <tr key={t.id}>
                                <td className="num">{fmtDate(t.date)}</td>
                                <td>
                                    {t.description !== ""
                                        ? t.description
                                        : t.category !== ""
                                          ? t.category
                                          : "—"}
                                </td>
                                <td className="admin-muted">{t.account}</td>
                                <td
                                    className="num"
                                    style={{
                                        color:
                                            normalizeKop(t.amount) >= 0
                                                ? "var(--m-income)"
                                                : undefined,
                                    }}
                                >
                                    {money(t.amount, t.currency)}
                                </td>
                            </tr>
                        ))}
                        {detail.recentTransactions.length === 0 && (
                            <tr>
                                <td className="admin-empty">No transactions</td>
                            </tr>
                        )}
                    </tbody>
                </table>
            </div>
        </div>
    );
}
