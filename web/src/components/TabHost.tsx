import TransactionSqlTab from "./TransactionSqlTab.jsx";
import { historyIncomplete } from "../engine/kernel.js";
import { lazy, memo, Suspense, useEffect, useLayoutEffect, useSyncExternalStore } from "react";
import { syncTabOrder, TAB_STRIP_WIDTH } from "../ui/tabStack.js";
import Tab, { type TabCollapse } from "../ui/Tab.jsx";
import { isDemo, useStore } from "../store.js";
import { accountBalances } from "../engine/analytics.js";
import { AccountReconcileTab, AccountEditTab } from "./AccountDialogs.jsx";
import TransferSuggestions from "./TransferSuggestions.jsx";
import AddTxTab from "./AddTxTab.jsx";
import AdminSqlTab from "./AdminSqlTab.jsx";
import AdminTxTab from "./AdminTxTab.jsx";
import SplitTransactionTab from "./SplitTransactionTab.jsx";
import type { Id, TabDescriptor, User } from "../types.js";

const MigratePanel = lazy(() => import("./MigratePanel.jsx"));
const ImportPanel = lazy(() => import("./ImportPanel.jsx"));
const ConnectionDialog = lazy(() => import("./ConnectionDialog.jsx"));

function BankSyncHost({ id, onClose }: { id: unknown; onClose: () => void }) {
    const snapshot = useStore((s) => s.snapshot);
    const account = snapshot?.accounts.find((a) => a.id === id);
    if (!snapshot) return null;
    if (!account) return <UnknownTab onClose={onClose} />;
    const connection = snapshot.connections?.find(
        (c) => c.bank !== "fns" && c.id === account.connectionId,
    );
    const close = () => {
        onClose();
        const trigger = document.querySelector<HTMLButtonElement>(
            `[data-sync-account="${account.id}"] button`,
        );
        (trigger ?? document.querySelector("main"))?.focus();
    };
    return (
        <Suspense
            fallback={
                <Tab title="Bank sync" onClose={close}>
                    <div role="status">Loading bank sync…</div>
                </Tab>
            }
        >
            <ConnectionDialog account={account} connection={connection ?? null} onClose={close} />
        </Suspense>
    );
}

function FnsSyncHost({ onClose }: { onClose: () => void }) {
    const snapshot = useStore((s) => s.snapshot);
    if (!snapshot) return null;
    if (isDemo()) return <UnknownTab onClose={onClose} />;
    const connection = snapshot.connections?.find(
        (c) => c.bank === "fns" && c.kind === "playwright",
    );
    return (
        <Suspense
            fallback={
                <Tab title="FNS receipts" onClose={onClose}>
                    <div role="status">Loading FNS sync…</div>
                </Tab>
            }
        >
            <ConnectionDialog account={null} connection={connection ?? null} onClose={onClose} />
        </Suspense>
    );
}

const isUser = (value: unknown): value is User =>
    typeof value === "object" &&
    value !== null &&
    "id" in value &&
    typeof value.id === "number" &&
    "email" in value &&
    typeof value.email === "string";

/**
 * Renders the store's global tab stack at the app-shell level, so open tabs
 * survive any in-app navigation — and, since the stack is persisted, a page
 * reload too. A tab only goes away when the user closes it (or its subject
 * disappears, e.g. the edited account got deleted).
 */

/** Drops a restored tab whose kind this build no longer knows about. */
function UnknownTab({ onClose }: { onClose: () => void }) {
    useEffect(() => {
        onClose();
    }, [onClose]);
    return null;
}

function AccountEditHost({ accountId, onClose }: { accountId?: Id; onClose: () => void }) {
    const account = useStore((s) =>
        accountId != null ? (s.snapshot?.accounts ?? []).find((a) => a.id === accountId) : null,
    );
    const missing = accountId != null && account == null;
    useEffect(() => {
        if (missing) onClose();
    }, [missing, onClose]);
    if (missing) return null;
    return <AccountEditTab account={account ?? {}} onClose={onClose} />;
}

function ReconcileHost({ id, onClose }: { id: unknown; onClose: () => void }) {
    const snapshot = useStore((s) => s.snapshot);
    const account = snapshot?.accounts.find((a) => a.id === id);
    useEffect(() => {
        if (snapshot && !account) onClose();
    }, [account, snapshot, onClose]);
    return account && snapshot && !historyIncomplete(snapshot) ? (
        <AccountReconcileTab
            account={account}
            balance={accountBalances(snapshot).get(account.id)!}
            onClose={onClose}
        />
    ) : null;
}

function TransactionSplitHost({
    collapse,
    transactionId,
    onClose,
}: {
    collapse: TabCollapse;
    transactionId?: Id;
    onClose: () => void;
}) {
    const transaction = useStore((s) =>
        transactionId != null
            ? (s.snapshot?.transactions ?? []).find((candidate) => candidate.id === transactionId)
            : null,
    );
    const loading = useStore((s) => s.txProgress !== null);
    const missing = transactionId != null && transaction == null && !loading;
    useEffect(() => {
        if (missing) onClose();
    }, [missing, onClose]);
    if (missing) return null;
    return (
        <SplitTransactionTab
            collapse={collapse}
            {...(transaction === undefined ? {} : { transaction })}
            onClose={onClose}
        />
    );
}

// Keep sibling editors out of the render path when one descriptor changes.
const HostedTab = memo(function HostedTab({ tab: t }: { tab: TabDescriptor }) {
    const closeTab = useStore((s) => s.closeTab);
    const close = () => closeTab(t.id);
    const account = accountTab(t, close);
    if (account) return account;
    if (t.kind === "transaction-sql") return <TransactionSqlTab onClose={close} />;
    if (t.kind === "find-transfers") return <TransferSuggestions onClose={close} />;
    if (t.kind === "tx-new") {
        return <AddTxTab onClose={close} />;
    }
    if (t.kind === "tx-split") {
        const transactionId =
            typeof t.props["transactionId"] === "number" ? t.props["transactionId"] : undefined;
        return (
            <TransactionSplitHost
                collapse={{
                    collapsed: t.props["collapsed"] === true,
                    onChange: (collapsed) => {
                        const state = useStore.getState();
                        state.setTabs(
                            state.tabs.map((tab) =>
                                tab.id === t.id
                                    ? {
                                          ...tab,
                                          props: { ...tab.props, collapsed, visited: true },
                                      }
                                    : tab,
                            ),
                        );
                    },
                }}

                {...(transactionId === undefined ? {} : { transactionId })}
                onClose={close}
            />
        );
    }
    return utilityTab(t, close);
});

function subscribeViewport(notify: () => void) {
    window.addEventListener("resize", notify);
    return () => window.removeEventListener("resize", notify);
}

const stripCapacity = () => Math.ceil(window.innerWidth / (TAB_STRIP_WIDTH + 1));

export default function TabHost() {
    const tabs = useStore((s) => s.tabs);
    const capacity = useSyncExternalStore(subscribeViewport, stripCapacity);
    useLayoutEffect(syncTabOrder, [tabs, capacity]);
    // Only mount as many unopened strips as could fit across the screen.
    // Closing a tab frees a slot; never discard an editor with a live draft.
    let stripSlots = capacity;
    return tabs.map((t) => {
        if (
            t.kind === "tx-split" &&
            t.props["collapsed"] === true &&
            t.props["visited"] !== true &&
            stripSlots-- <= 0
        )
            return null;
        return <HostedTab key={t.id} tab={t} />;
    });
}

function accountTab(t: TabDescriptor, close: () => void) {
    if (t.kind === "fns-sync") return <FnsSyncHost onClose={close} />;
    if (t.kind === "bank-sync") return <BankSyncHost id={t.props["accountId"]} onClose={close} />;
    if (t.kind === "account-reconcile")
        return <ReconcileHost id={t.props["accountId"]} onClose={close} />;
    if (t.kind === "account-edit") {
        const accountId =
            typeof t.props["accountId"] === "number" ? t.props["accountId"] : undefined;
        return (
            <AccountEditHost {...(accountId === undefined ? {} : { accountId })} onClose={close} />
        );
    }

    return null;
}

function utilityTab(t: TabDescriptor, close: () => void) {
    if (t.kind === "admin-tx") {
        const user = t.props["user"];
        if (!isUser(user)) return <UnknownTab onClose={close} />;
        return <AdminTxTab user={user} onClose={close} />;
    }
    if (t.kind === "admin-sql") {
        return <AdminSqlTab onClose={close} />;
    }
    if (t.kind === "migrate") {
        return (
            <Suspense
                fallback={
                    <Tab title="Migrate from spreadsheet" onClose={close}>
                        <div role="status">Loading…</div>
                    </Tab>
                }
            >
                <MigratePanel onClose={close} />
            </Suspense>
        );
    }
    if (t.kind === "statement-import") {
        return (
            <Suspense
                fallback={
                    <Tab title="Loading import" onClose={close}>
                        <div role="status">Loading…</div>
                    </Tab>
                }
            >
                <ImportPanel onClose={close} />
            </Suspense>
        );
    }
    return <UnknownTab onClose={close} />;
}
