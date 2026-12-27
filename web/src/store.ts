import {
    createPagingActions,
    type PagingActions,
    type Pages,
    firstRows,
    fillGeneration,
    restartPaging,
    invalidateWarmedLedger,
    warming,
    prefetchLedger,
} from "./store/paging.js";
import { createRemovalActions, type RemovalActions } from "./store/removals.js";
import {
    createVisibilityActions,
    type VisibilityActions,
    resetVisibility,
    hasPendingHiddenRead,
} from "./store/visibility.js";
import {
    createTransactionActions,
    type TransactionActions,
    resetTransactionEdits,
} from "./store/transactions.js";
import { resetBudgetWrites } from "./store/budgets.js";
import { createBudgetActions, type BudgetActions } from "./store/budgets.js";
import { epochs } from "./store/epochs.js";
import { clearRefundQueue } from "./store/refunds.js";
import { createRefundActions, type RefundActions } from "./store/refunds.js";
import { SessionChangedError } from "./store/context.js";
import { createCategoryActions, type CategoryActions } from "./store/categories.js";
import { createAccountActions, type AccountActions } from "./store/accounts.js";
import { createTransferActions, type TransferActions } from "./store/transfers.js";
import { stopReports } from "./engine/reportWorker.js";
import { forgetLedger } from "./ledgerCache.js";
import { endLoad } from "./loadTrace.js";
import { cursors } from "./live.js";
import { ensureKernelReady } from "./engine/kernel.js";
import { create } from "zustand";
import { api } from "./api.js";
import { loadTabs, saveTabs } from "./ui/tabPersist.js";
import type {
    Id,
    ImportResult,
    ImportRow,
    Snapshot,
    SyncResult,
    TabDescriptor,
    ToastMessage,
    Transaction,
    TransactionPatch,
    User,
} from "./types.js";

export interface StoreState
    extends
        PagingActions,
        RemovalActions,
        VisibilityActions,
        TransactionActions,
        BudgetActions,
        RefundActions,
        CategoryActions,
        AccountActions,
        TransferActions {
    sqlFilter: { sql: string; ids: Set<number> } | null;
    cursor: string | null;
    snapshot: Snapshot | null;
    loading: boolean;
    kernelPending: boolean;
    txProgress: { loaded: number; total: number; start?: () => void } | null;
    error: string | null;
    toast: ToastMessage | null;
    user: User | null;
    authChecked: boolean;
    authError: string | null;
    tabs: TabDescriptor[];
    hiddenTx: Transaction[] | null;
    adminTick: number;
    setTabs: (tabs: TabDescriptor[]) => boolean;
    openSplitTabs: (ids: Id[]) => boolean;
    openTab: (kind: string, props?: Record<string, unknown>, key?: string | null) => void;
    closeTab: (id: number) => void;
    closeTabByKey: (key: string) => void;
    bumpAdminTick: () => void;
    checkAuth: () => Promise<void>;
    login: (email: string, password: string) => Promise<void>;
    register: (email: string, password: string) => Promise<void>;
    patchMe: (patch: Partial<Pick<User, "defaultAccountId">>) => Promise<User>;
    logout: () => void;
    load: (options?: {
        preserveView?: boolean;
        budgetFloor?: number;
        ledgerEntry?: boolean;
        prefetch?: boolean;
        retryRevision?: boolean;
    }) => Promise<string | null>;
    notify: (toast: ToastMessage) => void;
    commitImport: (rows: ImportRow[]) => Promise<ImportResult>;
    createConnection: (body: {
        payLoginId?: Id;
        bank: string;
        kind: string;
        credentials: Record<string, string>;
    }) => Promise<{ id: Id }>;
    deleteConnection: (id: Id) => Promise<void>;
    backgroundSync: typeof api.backgroundSync;
    syncConnection: typeof api.syncConnection;
    submitConnectionSms: (id: Id, code: string, challengeId?: string) => Promise<SyncResult>;
    cancelConnectionSync: (id: Id, runId?: string) => Promise<void>;
}

export { TX_CHUNK, TX_FLUSH_MS, invalidateWarmedLedger } from "./store/paging.js";
/** Generation of the active older-page loader. */
let loadGeneration: { pendingSnapshot?: boolean } = {};

/** Rapid hide→unhide on one row must reach the server in order, or the earlier
 * PATCH could land last and win — so per-transaction PATCHes are chained. */
const txPatchChain = new Map<Id, Promise<unknown>>();
function trackTxMutation<T>(id: Id, next: Promise<T>): Promise<T> {
    epochs.txMutation = {};
    const tracked = next.finally(() => {
        epochs.txMutation = {};
        if (txPatchChain.get(id) === tracked) txPatchChain.delete(id);
    });
    txPatchChain.set(id, tracked);
    return tracked;
}
function chainedPatchTx(id: Id, patch: TransactionPatch | (() => TransactionPatch)) {
    const stamp = sessionStamp();
    const prev = txPatchChain.get(id);
    const send = () => {
        assertCurrentSession(stamp);
        return api.patchTx(id, typeof patch === "function" ? patch() : patch);
    };
    return trackTxMutation(id, prev ? prev.catch(() => {}).then(send) : send());
}

let budgetOperationTail: Promise<void> = Promise.resolve();
let budgetSessionToken: string | null = null;

function resetBudgetSession() {
    invalidateWarmedLedger();
    epochs.session = {};
    clearRefundQueue();
    epochs.hidden = {};
    epochs.txMutation = {};
    budgetSessionToken = null;
    resetBudgetWrites();
    resetVisibility();
}

function sessionStamp() {
    const token = localStorage.getItem("monori_token");
    if (token !== budgetSessionToken) {
        resetBudgetSession();
        budgetSessionToken = token;
    }
    return { epoch: epochs.session, token };
}

function currentSession(stamp: ReturnType<typeof sessionStamp>) {
    return stamp.epoch === epochs.session && stamp.token === localStorage.getItem("monori_token");
}
function assertCurrentSession(stamp: ReturnType<typeof sessionStamp>) {
    if (!currentSession(stamp)) {
        throw new SessionChangedError("session changed before budget operation completed");
    }
}

function chainedBudgetOperation<T>(
    stamp: ReturnType<typeof sessionStamp>,
    operation: () => Promise<T>,
): Promise<T> {
    const result = budgetOperationTail.then(async () => {
        assertCurrentSession(stamp);
        const value = await operation();
        assertCurrentSession(stamp);
        return value;
    });
    budgetOperationTail = result.then(
        () => undefined,
        () => undefined,
    );
    return result;
}

function requireSnapshot(snapshot: Snapshot | null): Snapshot {
    if (!snapshot) throw new Error("store snapshot is not loaded");
    return snapshot;
}

/** The public /demo page runs entirely on the bundled sample dataset: no auth,
 * no backend calls. Mutations still work but stay local (nothing is persisted). */
export const isDemo = () => {
    if (typeof window === "undefined") return false;
    const p = window.location.pathname.replace(/\/+$/, "");
    return p === "/demo" || p.startsWith("/demo/");
};

const MAX_OPEN_TABS = 7;
const restoredTabs = loadTabs().slice(0, MAX_OPEN_TABS);

// carries on past the restored ids, so a reopened tab never collides with one
// that came back from storage
let nextTabId = restoredTabs.reduce((max, t) => Math.max(max, t.id), 0) + 1;

function restartActiveFill() {
    const { txProgress, fillTransactions } = useStore.getState();
    if (txProgress) void fillTransactions(restartPaging());
}
export const useStore = create<StoreState>((set, get) => ({
    cursor: null,
    sqlFilter: null,
    snapshot: null,
    loading: true,
    kernelPending: false,
    /** `{loaded, total}` while the background fill runs, null when it's done. */
    txProgress: null,
    error: null,
    toast: null,
    user: null,
    authChecked: false,
    authError: null,

    // globally mounted side tabs (see TabHost): they belong to the app shell,
    // not a page, so navigating inside monori never closes them — and they are
    // mirrored into localStorage here, so a reload brings them back too
    tabs: restoredTabs,
    setTabs(tabs) {
        if (tabs.length > MAX_OPEN_TABS) {
            get().notify({
                title: "Tab limit reached",
                content: `Close a tab first. You can have up to ${MAX_OPEN_TABS} open tabs.`,
                theme: "danger",
            });
            return false;
        }
        saveTabs(tabs);
        set({ tabs });
        return true;
    },
    openTab(kind, props = {}, key = null) {
        const tabs = get().tabs;
        if (key != null && tabs.some((t) => t.key === key)) return;
        get().setTabs([...tabs, { id: nextTabId++, key, kind, props }]);
    },
    openSplitTabs(ids) {
        const tabs = get().tabs;
        const existing = new Map(tabs.map((tab) => [tab.key, tab]));
        const batch = ids.map((transactionId, index) => {
            const key = `tx-split-${transactionId}`;
            const previous = existing.get(key);
            const id = previous?.id ?? nextTabId++;
            existing.delete(key);
            return {
                id,
                key,
                kind: "tx-split",
                props: {
                    transactionId,
                    collapsed: index > 0,
                    ...(previous &&
                        (previous.props["visited"] === true ||
                            previous.props["collapsed"] !== true) && { visited: true }),
                },
            };
        });
        return get().setTabs([...tabs.filter((tab) => existing.has(tab.key)), ...batch]);
    },
    closeTab(id) {
        get().setTabs(get().tabs.filter((t) => t.id !== id));
    },
    closeTabByKey(key) {
        get().setTabs(get().tabs.filter((t) => t.key !== key));
    },

    // bumped by tabs that mutate admin data; the Admin page re-fetches while
    // mounted instead of holding a page callback inside persistent tab props
    adminTick: 0,
    bumpAdminTick() {
        set({ adminTick: get().adminTick + 1 });
    },

    async checkAuth() {
        set({ authError: null });
        if (isDemo()) {
            set({ authChecked: true });
            return;
        }
        let token;
        try {
            token = localStorage.getItem("monori_token");
        } catch {
            set({ authError: "Allow browser storage to sign in." });
            return;
        }
        if (token == null || token === "") {
            // no session — drop any restored tabs so they cannot resurface for
            // whoever signs in on this browser next
            get().setTabs([]);
            resetBudgetSession();
            set({ authChecked: true });
            return;
        }
        try {
            const user = await api.authMe(token);
            resetBudgetSession();
            set({ user, authChecked: true });
        } catch (reason) {
            if (!(reason instanceof Error && reason.cause === 401)) {
                set({ authError: "Cannot verify your session. Check your connection." });
                return;
            }
            resetBudgetSession();
            try {
                localStorage.removeItem("monori_token");
            } catch {
                set({ authError: "Allow browser storage to sign in." });
                return;
            }
            get().setTabs([]);
            set({ user: null, authChecked: true });
        }
    },

    async login(email, password) {
        const { access_token } = await api.authLogin(email, password);
        resetBudgetSession();
        localStorage.setItem("monori_token", access_token);
        const user = await api.authMe(access_token);
        set({ user });
    },

    async register(email, password) {
        await api.authRegister(email, password);
        await get().login(email, password);
    },

    async patchMe(patch) {
        const user = await api.authPatchMe(patch);
        set({ user });
        return user;
    },

    logout() {
        stopReports();
        endLoad();
        forgetLedger();
        loadGeneration = {};
        restartPaging();
        resetBudgetSession();
        localStorage.removeItem("monori_token");
        get().setTabs([]);
        set({
            user: null,
            sqlFilter: null,
            snapshot: null,
            txProgress: null,
            hiddenTx: null,
            cursor: null,
            toast: null,
        });
    },

    /**
     * Budget-only clients receive one complete projection. Other routes page the ledger.
     */
    async load({
        preserveView = false,
        budgetFloor,
        ledgerEntry = false,
        prefetch = false,
        retryRevision = true,
    } = {}) {
        // claimed before the await, so two overlapping loads (React StrictMode
        // remounts, a reload during a fill) leave only the last one filling
        const request: typeof loadGeneration = (loadGeneration = { pendingSnapshot: true });
        const ownerToken = localStorage.getItem("monori_token");
        const previous = get().snapshot;
        const sameSession = () => ownerToken === localStorage.getItem("monori_token");
        const checkSession = () => {
            if (!sameSession()) throw new SessionChangedError("Session changed. Reload the page.");
        };
        const warm =
            budgetFloor == null && warming?.owner === previous && warming.token === ownerToken
                ? warming
                : undefined;
        invalidateWarmedLedger();
        let pages: Pages | undefined;
        const mutationEpoch = epochs.txMutation;
        const generation = preserveView ? fillGeneration : restartPaging();
        // Do not briefly render a prior account's hidden ledger while the new
        // snapshot is loading. The epoch also discards any old hidden request.
        const reloadHidden = get().hiddenTx !== null;
        if (!preserveView) {
            epochs.hidden = {};
            set({ hiddenTx: null, sqlFilter: null });
        }
        try {
            if (isDemo()) {
                const [{ createDemoView }] = await Promise.all([
                    import("./demo/demoData.js"),
                    ensureKernelReady(),
                ]);
                if (request !== loadGeneration || !isDemo()) return null;
                restartPaging();
                const snapshot = createDemoView(import.meta.env.MODE);
                epochs.snapshotReplacement = {};
                set({
                    snapshot: { ...snapshot, transactionsTotal: snapshot.transactions.length },
                    kernelPending: false,
                    loading: false,
                    error: null,
                    txProgress: null,
                });
                return null;
            }
            if (get().snapshot?.budgetView) await budgetOperationTail;
            const kernel = ensureKernelReady();
            void kernel.catch(() => {});
            const cached = warm && (await warm.first);
            let snapshot: Snapshot;
            if (
                cached &&
                previous &&
                get().snapshot === previous &&
                cursors.get(cached) === cursors.get(previous) &&
                cached.transactionsTotal === previous.transactionsTotal
            ) {
                snapshot = cached;
                pages = warm.pages;
            } else {
                if (request !== loadGeneration)
                    return "Transaction list changed during refresh. Please retry.";
                checkSession();
                snapshot = await api.snapshot(
                    ledgerEntry ? firstRows : { light: true, budgetFloor },
                );
            }
            const bootstrap = snapshot.budgetView?.initial != null;
            if (!bootstrap) await kernel;
            if (
                request !== loadGeneration ||
                generation !== fillGeneration ||
                (preserveView && mutationEpoch !== epochs.txMutation)
            )
                return "Transaction list changed during refresh. Please retry.";
            checkSession();
            epochs.snapshotReplacement = {};
            const loaded = snapshot.transactions.length;
            const total = snapshot.transactionsTotal ?? loaded;
            // Commit the first rows before paging, even on a cold lazy route.
            const start = () => {
                if (generation === fillGeneration && sameSession())
                    void get().fillTransactions(restartPaging(), pages, "staged", retryRevision);
            };
            const staged = ledgerEntry && loaded < total;
            request.pendingSnapshot = false;
            set({
                snapshot,
                cursor: cursors.get(snapshot) ?? null,
                loading: false,
                error: null,
                txProgress: staged ? { loaded, total, start } : null,
                kernelPending: bootstrap,
            });
            if (bootstrap) {
                try {
                    await kernel;
                } catch (e) {
                    const error = String(e);
                    if (request === loadGeneration && sameSession())
                        set({ error, loading: false, txProgress: null, kernelPending: false });
                    return error;
                }
                if (request !== loadGeneration || !sameSession())
                    return "Transaction list changed during refresh. Please retry.";
                set({ kernelPending: false });
            }
            if (snapshot.budgetView) {
                // Give the budget request exclusive priority over speculative ledger reads.
                if (
                    prefetch &&
                    request === loadGeneration &&
                    get().snapshot === snapshot &&
                    sameSession()
                )
                    prefetchLedger(snapshot, ownerToken);
                return null;
            }
            invalidateWarmedLedger();
            if (reloadHidden) void get().loadHiddenTx();
            if (staged) return null;
        } catch (e) {
            const error = String(e);
            if (request === loadGeneration) invalidateWarmedLedger();
            if (request === loadGeneration && generation === fillGeneration && !preserveView)
                set({ error, loading: false, txProgress: null, kernelPending: false });
            return error;
        } finally {
            request.pendingSnapshot = false;
        }
        const fill = get().fillTransactions(restartPaging(), pages, true, retryRevision);
        // A revision retry is part of the original fill, including any edit awaiting it.
        if (!retryRevision) await fill;
        return null;
    },

    ...createPagingActions({ get, set, requireSnapshot }),
    notify(toast) {
        set({ toast });
    },

    ...createBudgetActions({
        get,
        set,
        isDemo,
        requireSnapshot,
        sessionStamp,
        assertCurrentSession,
        chainedBudgetOperation,
    }),
    ...createTransactionActions({
        get,
        set,
        isDemo,
        requireSnapshot,
        sessionStamp,
        currentSession,
        chainedPatchTx,
        restartActiveFill,
    }),
    ...createRefundActions({ get, set, isDemo, requireSnapshot, sessionStamp }),
    ...createRemovalActions({
        get,
        set,
        isDemo,
        requireSnapshot,
        sessionStamp,
        assertCurrentSession,
        txPatchChain,
        trackTxMutation,
        restartActiveFill,
    }),
    /** Hidden transactions live outside the snapshot on purpose: nothing in
     * the app (budgets, analytics, balances) can see them by accident. null
     * until the transactions page first asks for them. */
    hiddenTx: null,

    ...createVisibilityActions({
        sessionStamp,
        get,
        set,
        isDemo,
        requireSnapshot,
        chainedPatchTx,
        restartActiveFill,
    }),
    ...createAccountActions({
        get,
        set,
        isDemo,
        requireSnapshot,
        sessionStamp,
        assertCurrentSession,
    }),

    ...createTransferActions({
        get,
        set,
        isDemo,
        requireSnapshot: () => requireSnapshot(get().snapshot),
        restartActiveFill,
        afterPendingMutation(id, action) {
            const stamp = sessionStamp();
            const pending = txPatchChain.get(id);
            const run = async () => {
                await pending;
                assertCurrentSession(stamp);
                return action(() => assertCurrentSession(stamp));
            };
            return trackTxMutation(id, run());
        },
    }),

    ...createCategoryActions({
        get,
        set,
        isDemo,
        requireSnapshot,
        sessionStamp,
        assertCurrentSession,
        chainedBudgetOperation,
    }),
    async commitImport(rows) {
        if (isDemo()) return { imported: 0, skipped: 0, demo: true };
        const res = await api.importCommit(rows);
        await get().load();
        return res;
    },

    async createConnection(body) {
        if (isDemo()) throw new Error("Bank sync is not available in the demo");
        const conn = await api.createConnection(body);
        await get().load();
        return conn;
    },

    async deleteConnection(id) {
        if (isDemo()) return;
        await api.deleteConnection(id);
        await get().load();
    },

    async backgroundSync(...args) {
        if (isDemo()) throw new Error("Bank sync is not available in the demo");
        const res = await api.backgroundSync(...args);
        if (!("runId" in res) && res.status !== "awaiting_sms") await refreshBankView(get());
        return res;
    },
    async syncConnection(...args) {
        if (isDemo()) throw new Error("Bank sync is not available in the demo");
        const res = await api.syncConnection(...args);
        if (res.status !== "awaiting_sms") await refreshBankView(get());
        return res;
    },

    async submitConnectionSms(...args) {
        if (isDemo()) throw new Error("Bank sync is not available in the demo");
        const res = await api.submitConnectionSms(...args);
        if (res.status !== "awaiting_sms") await refreshBankView(get());
        return res;
    },

    async cancelConnectionSync(...args) {
        if (isDemo()) return;
        await api.cancelConnectionSync(...args);
        await refreshBankView(get());
    },
}));

async function refreshBankView({ load, notify }: StoreState) {
    const error = await load({ preserveView: true });
    if (error !== null) {
        notify({
            title: "Bank request succeeded, but refresh failed",
            theme: "warning",
            content: `${error} Reload the page to refresh transactions and balances.`,
        });
    }
}

useStore.subscribe((state, previous) => {
    if (state.snapshot !== previous.snapshot || state.user?.id !== previous.user?.id) stopReports();
});

const initialStoreState = useStore.getState();
const initialSnapshot = structuredClone(initialStoreState.snapshot);
const initialTabs = structuredClone(initialStoreState.tabs);
const initialNextTabId = nextTabId;

export function resetStoreForTests() {
    invalidateWarmedLedger();
    restartPaging();
    loadGeneration = {};
    epochs.snapshotReplacement = {};
    epochs.hidden = {};
    txPatchChain.clear();
    epochs.txMutation = {};
    resetTransactionEdits();
    budgetOperationTail = Promise.resolve();
    epochs.session = {};
    clearRefundQueue();
    resetBudgetWrites();
    resetVisibility();
    nextTabId = initialNextTabId;
    useStore.setState(
        {
            ...initialStoreState,
            snapshot: structuredClone(initialSnapshot),
            tabs: structuredClone(initialTabs),
        },
        true,
    );
}

export async function refreshLive(current: () => boolean) {
    const before = useStore.getState();
    if (
        loadGeneration.pendingSnapshot === true ||
        !before.snapshot ||
        before.txProgress ||
        before.loading
    )
        return false;
    const generation = loadGeneration;
    const view = before.snapshot.budgetView;
    const snapshot = view ? await api.snapshot({ budgetFloor: view.floor }) : await api.snapshot();
    const ownsSnapshot = () =>
        current() &&
        useStore.getState().snapshot === before.snapshot &&
        generation === loadGeneration;
    if (!ownsSnapshot()) return false;
    // A successful refresh must not clear an initialization failure without a ready kernel.
    if (!useStore.getState().kernelPending) {
        await ensureKernelReady();
        if (!ownsSnapshot()) return false;
    }
    const state = useStore.getState();
    invalidateWarmedLedger();
    epochs.snapshotReplacement = {};
    restartPaging();
    const reloadHidden = state.hiddenTx !== null || hasPendingHiddenRead();
    useStore.setState({
        snapshot,
        error: null,
        hiddenTx: null,
        cursor: cursors.get(snapshot) ?? state.cursor,
    });
    if (reloadHidden) void state.loadHiddenTx();
    return true;
}
