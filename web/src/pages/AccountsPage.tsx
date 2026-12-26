import {
    useEffect,
    useLayoutEffect,
    useMemo,
    useRef,
    useState,
    type CSSProperties,
    type PointerEvent as ReactPointerEvent,
} from "react";
import RowMenu from "../ui/RowMenu.jsx";
import Tag from "../ui/Tag.jsx";
import { Plus, Grip } from "@gravity-ui/icons";
import { useBaseCurrency, useStore, isDemo } from "../store.js";
import { api } from "../api.js";
import { accountBalances } from "../engine/analytics.js";
import { isMixedCurrency, totalInBase } from "../money.js";
import AccountBadge from "../components/AccountBadge.jsx";
import { money } from "../format.js";
import { AccountDeleteDialog } from "../components/AccountDialogs.jsx";
import "./accounts.css";
import PageLoader from "../components/PageLoader.jsx";
import type { Account, Connection, Id, Snapshot } from "../types.js";

const TYPE_LABEL: Record<string, string> = {
    card: "Card",
    cash: "Cash",
    savings: "Savings",
    other: "Other",
};

interface AccountDrag {
    fromIndex: number;
    targetIndex: number;
    startY: number;
    dy: number;
    rowH: number;
}

export default function AccountsPage() {
    const snapshot = useStore((s) => s.snapshot);
    const refreshing = useStore((s) => s.txProgress != null);
    // Never calculate balances from a partially refreshed ledger.
    const [complete, setComplete] = useState<Snapshot | null>(null);
    useLayoutEffect(() => {
        if (!refreshing) setComplete(snapshot);
    }, [refreshing, snapshot]);
    const visible = refreshing ? complete : snapshot;
    if (!visible) return <PageLoader />;
    return <AccountList snapshot={visible} refreshing={refreshing} />;
}

function AccountList({ snapshot, refreshing }: { snapshot: Snapshot; refreshing: boolean }) {
    const notify = useStore((s) => s.notify);
    const openTab = useStore((s) => s.openTab);
    const [deleting, setDeleting] = useState<Account | null>(null);

    const currentBaseCurrency = useBaseCurrency();
    const baseCurrency = snapshot.baseCurrency ?? currentBaseCurrency;
    const accounts = snapshot.accounts;
    const connByAccount = useMemo(() => {
        const connections = snapshot.connections === undefined ? [] : snapshot.connections;
        const byId = new Map(connections.map((c) => [c.id, c]));
        const m = new Map<Id, Connection>();
        for (const a of snapshot.accounts) {
            const conn = a.connectionId != null ? byId.get(a.connectionId) : null;
            if (conn != null && conn.bank !== "fns") m.set(a.id, conn);
        }
        return m;
    }, [snapshot.connections, snapshot.accounts]);
    const balances = useMemo(() => accountBalances(snapshot), [snapshot]);
    const mixedCurrency = isMixedCurrency(accounts, baseCurrency);
    const total = useMemo(
        () => totalInBase(accounts, balances, baseCurrency, snapshot.rates ?? []),
        [accounts, balances, baseCurrency, snapshot.rates],
    );

    const commitOrder = (ids: Id[]) => {
        if (useStore.getState().snapshot !== snapshot) return;
        const reordered = ids
            .map((id) => accounts.find((account) => account.id === id))
            .filter((account): account is Account => account !== undefined);
        useStore.setState({ snapshot: { ...snapshot, accounts: reordered } });
        if (isDemo()) return;
        api.reorderAccounts(ids).catch((e) =>
            notify({ title: "Failed to reorder", theme: "danger", content: String(e) }),
        );
    };

    const [drag, setDrag] = useState<AccountDrag | null>(null);
    const dragRef = useRef<AccountDrag | null>(null);
    const accountsRef = useRef(accounts);
    accountsRef.current = accounts;
    const commitRef = useRef(commitOrder);
    commitRef.current = commitOrder;
    const dragging = drag !== null;

    const startDrag = (e: ReactPointerEvent<HTMLButtonElement>, fromIndex: number) => {
        if (e.button !== 0) return;
        e.preventDefault();
        const row = e.currentTarget.closest<HTMLElement>(".account-row");
        if (!row) return;
        const rowH = row.getBoundingClientRect().height;
        const st = { fromIndex, targetIndex: fromIndex, startY: e.clientY, dy: 0, rowH };
        dragRef.current = st;
        setDrag(st);
        document.body.style.userSelect = "none";
    };

    useEffect(() => {
        if (!dragging) return;
        const onMove = (e: PointerEvent) => {
            const st = dragRef.current;
            if (!st) return;
            const dy = e.clientY - st.startY;
            const n = accountsRef.current.length;
            const targetIndex = Math.max(
                0,
                Math.min(n - 1, st.fromIndex + Math.round(dy / st.rowH)),
            );
            dragRef.current = { ...st, dy, targetIndex };
            setDrag(dragRef.current);
        };
        const onUp = () => {
            const st = dragRef.current;
            document.body.style.userSelect = "";
            dragRef.current = null;
            setDrag(null);
            if (!st) return;
            if (st.targetIndex !== st.fromIndex) {
                const ids = accountsRef.current.map((a) => a.id);
                const [moved] = ids.splice(st.fromIndex, 1);
                if (moved !== undefined) ids.splice(st.targetIndex, 0, moved);
                commitRef.current(ids);
            }
        };
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
        return () => {
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
        };
    }, [dragging]);

    const rowStyle = (i: number): CSSProperties | undefined => {
        if (!drag) return undefined;
        const { fromIndex, targetIndex, dy, rowH } = drag;
        if (i === fromIndex) {
            const n = accounts.length;
            const clamped = Math.max(-fromIndex * rowH, Math.min((n - 1 - fromIndex) * rowH, dy));
            return { transform: `translateY(${clamped}px)`, transition: "none", zIndex: 2 };
        }
        let shift = 0;
        if (fromIndex < targetIndex && i > fromIndex && i <= targetIndex) shift = -1;
        else if (fromIndex > targetIndex && i >= targetIndex && i < fromIndex) shift = 1;
        return {
            transform: `translateY(${shift * rowH}px)`,
            transition: "transform 0.18s cubic-bezier(0.2, 0, 0, 1)",
        };
    };

    return (
        <div className="fade-in" inert={refreshing} aria-busy={refreshing}>
            <div className="budget-toolbar">
                <h1 className="page-title" style={{ margin: 0 }}>
                    Accounts
                </h1>
                {mixedCurrency && (
                    <div className="accounts-total">
                        <span className="accounts-total__label">Total</span>
                        <span className="accounts-total__value num">
                            {money(total, baseCurrency)}
                        </span>
                    </div>
                )}
            </div>

            <div className="card account-list">
                {accounts.map((a, i) => {
                    const isDragged = drag?.fromIndex === i;
                    const connection = connByAccount.get(a.id);
                    return (
                        <div
                            key={a.id}
                            className={`account-row account-row_draggable${isDragged ? " account-row_dragging" : ""}`}
                            style={rowStyle(i)}
                        >
                            <button
                                type="button"
                                className="account-row__grip"
                                onPointerDown={(e) => startDrag(e, i)}
                                aria-label="Drag to reorder"
                            >
                                <Grip width={16} height={16} />
                            </button>
                            <AccountBadge account={a} size={32} />
                            <div className="account-row__main">
                                <span className="account-row__name">{a.name}</span>
                                <Tag theme="unknown">{TYPE_LABEL[a.type] ?? a.type}</Tag>
                                <Tag theme={a.offBudget === true ? "info" : "unknown"}>
                                    {a.offBudget === true ? "Off budget" : "On budget"}
                                </Tag>
                                {a.archived && <Tag theme="warning">archived</Tag>}
                                {connection && (
                                    <Tag
                                        theme={
                                            connection.status === "error"
                                                ? "danger"
                                                : connection.status === "connected"
                                                  ? "success"
                                                  : "info"
                                        }
                                    >
                                        {connection.status === "connected"
                                            ? "synced"
                                            : connection.status}
                                    </Tag>
                                )}
                            </div>
                            <span className="account-row__balance num">
                                {money(balances.get(a.id)!, a.currency)}
                            </span>
                            <div className="account-row__actions" data-sync-account={a.id}>
                                <RowMenu
                                    size="s"
                                    items={[
                                        {
                                            text: "Edit",
                                            action: () =>
                                                openTab(
                                                    "account-edit",
                                                    { accountId: a.id },
                                                    `account-edit:${a.id}`,
                                                ),
                                        },
                                        {
                                            text: "Reconcile",
                                            action: () =>
                                                openTab(
                                                    "account-reconcile",
                                                    { accountId: a.id },
                                                    `account-reconcile:${a.id}`,
                                                ),
                                        },
                                        {
                                            text: connByAccount.has(a.id)
                                                ? "Bank sync"
                                                : "Connect bank",
                                            action: () =>
                                                openTab(
                                                    "bank-sync",
                                                    { accountId: a.id },
                                                    `bank-sync:${a.id}`,
                                                ),
                                        },
                                        {
                                            text: a.archived ? "Unarchive" : "Archive",
                                            action: () =>
                                                void useStore
                                                    .getState()
                                                    .patchAccount(a.id, { archived: !a.archived })
                                                    .catch((e) =>
                                                        notify({
                                                            title: "Failed to update account",
                                                            theme: "danger",
                                                            content: String(e),
                                                        }),
                                                    ),
                                        },
                                        {
                                            text: "Delete",
                                            theme: "danger",
                                            action: () => setDeleting(a),
                                        },
                                    ]}
                                />
                            </div>
                        </div>
                    );
                })}
                <button
                    type="button"
                    className="account-row account-row_add"
                    onClick={() => openTab("account-edit", {}, "account-new")}
                >
                    <Plus width={16} height={16} />
                    <span>New account</span>
                </button>
            </div>

            {deleting && (
                <AccountDeleteDialog
                    account={deleting}
                    accounts={accounts}
                    onClose={() => setDeleting(null)}
                />
            )}
        </div>
    );
}
