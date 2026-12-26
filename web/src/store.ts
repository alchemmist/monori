import { localTables, saveTable, restoreTable } from "./engine/localTable.js";
import { stopReports, addReportPage } from "./engine/reportWorker.js";
import {
    LedgerFill,
    nativeSnapshot,
    packets,
    takeSeed,
    peekSeed,
    revisions,
    withBudgets,
} from "./engine/ledger.js";
import { forgetLedger } from "./ledgerCache.js";
import { endLoad } from "./loadTrace.js";
import { cursors } from "./live.js";
import { z } from "zod";
import { ensureKernelReady, utility, balances, number as minor } from "./engine/kernel.js";
import { create } from "zustand";
import { api } from "./api.js";
import { normalizeCurrency, DEFAULT_CURRENCY } from "./currencies.js";
import { convertAmount } from "./money.js";
import { mergeCategories } from "./mergeCategories.js";
import { compareTx, mergeTransactions } from "./mergeTransactions.js";
import { refundMerchantKeys } from "./engine/refunds.js";
import { loadTabs, saveTabs } from "./ui/tabPersist.js";
import type {
    AccountCreate,
    AccountPatch,
    ReconcileEvent,
    BudgetCell,
    CategoryCreate,
    CategoryPatch,
    Id,
    ImportResult,
    ImportRow,
    Snapshot,
    SyncResult,
    TabDescriptor,
    ToastMessage,
    Transaction,
    TransactionPage,
    TransactionCreate,
    TransactionPatch,
    TransactionSplit,
    TransferCreate,
    TransferReview,
    TransferSuggestion,
    User,
} from "./types.js";

const TRANSACTION_PATCH_KEYS = [
    "date",
    "amount",
    "currency",
    "accountId",
    "description",
    "bankCategory",
    "mcc",
    "categoryId",
    "comment",
    "hidden",
] satisfies ReadonlyArray<keyof TransactionPatch>;

interface StoreState {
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
    patchMe: (patch: Partial<Pick<User, "defaultAccountId" | "baseCurrency">>) => Promise<User>;
    logout: () => void;
    load: (options?: {
        preserveView?: boolean;
        budgetFloor?: number;
        ledgerEntry?: boolean;
        prefetch?: boolean;
        retryRevision?: boolean;
    }) => Promise<string | null>;
    fillTransactions: (
        generation?: object,
        pages?: Pages,
        native?: boolean | "staged",
        retryRevision?: boolean,
    ) => Promise<void>;
    notify: (toast: ToastMessage) => void;
    setBudget: (categoryId: Id, year: number, month: number, amount: number) => Promise<void>;
    fillBudgetForward: (categoryId: Id, year: number, month: number) => Promise<number>;
    setBudgets: (cells: BudgetCell[]) => Promise<void>;
    copyBudgetYear: (fromYear: number, toYear: number) => Promise<number>;
    setTxCategory: (txId: Id, categoryId: Id | null) => void;
    addTransaction: (body: TransactionCreate) => Promise<Transaction>;
    updateTransaction: (txId: Id, patch: TransactionPatch) => Promise<void>;
    replaceTransactionSplits: (
        txId: Id,
        parts: Array<Omit<TransactionSplit, "id">>,
    ) => Promise<TransactionSplit[] | undefined>;
    refundSuggestions: (
        txId: Id,
        includeAll?: boolean,
        sourceUid?: string,
    ) => Promise<Transaction[]>;
    linkRefund: (
        txId: Id,
        originalId: Id,
        partUid?: string,
        source?: TransactionSplit,
    ) => Promise<void>;
    unlinkRefund: (txId: Id) => Promise<void>;
    bulkTransactions: (
        action: "hide" | "unhide" | "delete",
        ids: Id[],
        expected: (string | null)[],
    ) => Promise<void>;
    deleteTransaction: (txId: Id) => Promise<boolean>;
    loadHiddenTx: () => Promise<void>;
    hideTx: (txId: Id, describeError?: (error: unknown) => string) => void;
    unhideTx: (txId: Id, describeError?: (error: unknown) => string) => void;
    setTxAccount: (txId: Id, accountId: Id) => void;
    baseCurrency: () => string;
    rates: () => import("./types.js").ExchangeRate[];
    setBaseCurrency: (code: string) => Promise<void>;
    refreshRates: (days?: number) => Promise<{ repriced: number }>;
    setRate: (
        code: string,
        rubPerUnit: number,
        day?: string | null,
    ) => Promise<{ repriced: number }>;
    createAccount: (body: AccountCreate) => Promise<Id>;
    patchAccount: (id: Id, patch: AccountPatch) => Promise<void>;
    deleteAccount: (id: Id, reassignTo?: Id | null) => Promise<void>;
    reconcileHistory: (id: Id) => Promise<ReconcileEvent[]>;
    reconcileAccount: (id: Id, actualBalance: number) => Promise<{ delta: number }>;
    convertToTransfer: (
        txId: Id,
        accountId: Id,
        categoryId?: Id,
    ) => Promise<{ transferId: string; refreshError: string | null }>;
    createTransfer: (body: TransferCreate) => Promise<string>;
    linkTransfer: (outTxId: Id, inTxId: Id, accounts?: TransferReview) => Promise<string>;
    splitTransfer: (transferId: string | string[]) => Promise<void>;
    deleteTransferWithLegs: (transferId: string) => Promise<void>;
    transferSuggestions: () => Promise<{ rows: TransferSuggestion[]; transactions: Transaction[] }>;
    dismissTransferSuggestion: (outTxId: Id, inTxId: Id) => Promise<void>;
    detectTransfers: () => Promise<{ merged: string[]; suggested: number }>;
    createCategory: (body: CategoryCreate) => Promise<Id>;
    patchCategory: (id: Id, patch: CategoryPatch) => Promise<void>;
    archiveGoal: (id: Id) => Promise<void>;
    deleteCategory: (id: Id) => Promise<void>;
    mergeCategory: (id: Id, into: Id) => Promise<void>;
    moveCategory: (
        id: Id,
        toGroupId: Id,
        orderedIds: Id[],
        categoryPatch?: CategoryPatch,
    ) => Promise<void>;
    createGroup: (body: { name: string; kind: string }) => Promise<Id>;
    patchGroup: (id: Id, patch: { name?: string; kind?: string }) => Promise<void>;
    deleteGroup: (id: Id) => Promise<void>;
    reorderGroups: (orderedIds: Id[]) => Promise<void>;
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

/** Rows per background chunk once the light snapshot has painted. */
export const TX_CHUNK = 5000;

/** How long chunks are allowed to pile up before they land in the snapshot.
 * Every snapshot write re-runs the budget/dashboard math over the whole ledger,
 * so on a fast link the chunks are coalesced instead of recomputing per chunk. */
export const TX_FLUSH_MS = 250;

/** Generation of the active older-page loader. */
let fillGeneration = {};
let loadGeneration: { pendingSnapshot?: boolean } = {};

type Pages = Map<number, Promise<TransactionPage | null>>;
const firstRows = { light: true, limit: 100 };

// Keep speculative reads outside Zustand: no progress events or budget rerenders.
function warmLedger(owner: Snapshot, token: string | null) {
    const first = api.snapshot(firstRows).catch(() => null);
    const pages: Pages = new Map();
    const job = { first, pages, token, owner };
    void first.then(async (snapshot) => {
        // On SQLite, prefetch only the seed. A verified table can service
        // navigation without reading or retaining any older pages.
        if (!snapshot || localStorage.getItem("monori_ledger_storage") === "sqlite") return;
        let offset = snapshot.transactions.length;
        while (
            warming === job &&
            token === localStorage.getItem("monori_token") &&
            offset < (snapshot.transactionsTotal ?? offset)
        ) {
            const pending = api
                .transactions({
                    limit: TX_CHUNK,
                    offset,
                    ...(revisions.has(snapshot) ? { snapshot } : {}),
                })
                .catch(() => null);
            pages.set(offset, pending);
            const page = await pending;
            if (!page) break;
            const count = page.rowCount ?? page.rows.length;
            if (count < TX_CHUNK) break;
            offset += count;
        }
    });
    return job;
}
let warming: ReturnType<typeof warmLedger> | undefined;

// A server-side write can leave the budget snapshot (the prefetch owner) unchanged.
export function invalidateWarmedLedger() {
    warming = undefined;
}

let snapshotReplacementEpoch = {};

/** Each hidden-list read owns its response; session changes invalidate old reads. */
let hiddenEpoch = {};
let hiddenRequest: object | null = null;
let hiddenRevisions = new Map<
    Id,
    { revision: { hidden: boolean; row: Transaction }; confirmedHidden: boolean }
>();
let txMutationEpoch = {};

function removeTransactions(snapshot: Snapshot, hiddenTx: Transaction[] | null, ids: Set<Id>) {
    const removeRelationships = (rows: Transaction[]) =>
        rows
            .filter((t) => !ids.has(t.id))
            .map((transaction) => {
                let updated = transaction;
                if (transaction.refundOfId != null && ids.has(transaction.refundOfId))
                    updated = {
                        ...updated,
                        refundOfId: null,
                        refundPartId: null,
                        categoryId: null,
                    };
                if (transaction.refundIds?.some((id) => ids.has(id)) === true)
                    updated = {
                        ...updated,
                        refundIds: transaction.refundIds.filter((refundId) => !ids.has(refundId)),
                    };
                return updated;
            });
    const transactions = removeRelationships(snapshot.transactions);
    return {
        snapshot: {
            ...snapshot,
            ...(snapshot.demoReconciles && {
                demoReconciles: Object.fromEntries(
                    Object.entries(snapshot.demoReconciles).map(([id, events]) => [
                        id,
                        events.map((event) =>
                            event.adjustmentTxId != null && ids.has(event.adjustmentTxId)
                                ? { ...event, adjustmentTxId: null }
                                : event,
                        ),
                    ]),
                ),
            }),
            transactions,
            transfers: snapshot.transfers.filter((t) => !ids.has(t.outTxId) && !ids.has(t.inTxId)),
            transactionsTotal: Math.max(
                0,
                (snapshot.transactionsTotal ?? snapshot.transactions.length) -
                    snapshot.transactions.length +
                    transactions.length,
            ),
        },
        hiddenTx: hiddenTx == null ? null : removeRelationships(hiddenTx),
    };
}

/** Rapid hide→unhide on one row must reach the server in order, or the earlier
 * PATCH could land last and win — so per-transaction PATCHes are chained. */
const txPatchChain = new Map<Id, Promise<unknown>>();
function trackTxMutation<T>(id: Id, next: Promise<T>): Promise<T> {
    txMutationEpoch = {};
    const tracked = next.finally(() => {
        txMutationEpoch = {};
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

const refundMutationChain = new Map<Id, Promise<void>>();
function chainedRefundMutation(id: Id, mutation: () => Promise<void>) {
    const previous = refundMutationChain.get(id) ?? Promise.resolve();
    const next = previous.catch(() => {}).then(mutation);
    refundMutationChain.set(id, next);
    next.catch(() => {}).finally(() => {
        if (refundMutationChain.get(id) === next) refundMutationChain.delete(id);
    });
    return next;
}

let budgetOperationTail: Promise<void> = Promise.resolve();
let nextBudgetRevision = 0;
const budgetRevisions = new Map<string, number>();
const failedBudgetWrites = new Map<string, unknown>();
let budgetBaselines = new Map<string, BudgetCell | undefined>();
let sessionEpoch = {};
let budgetSessionToken: string | null = null;

class SessionChangedError extends Error {}

function resetBudgetSession() {
    warming = undefined;
    sessionEpoch = {};
    hiddenEpoch = {};
    txMutationEpoch = {};
    budgetSessionToken = null;
    nextBudgetRevision = 0;
    budgetRevisions.clear();
    failedBudgetWrites.clear();
    budgetBaselines = new Map();
    hiddenRevisions = new Map();
}

function sessionStamp() {
    const token = localStorage.getItem("monori_token");
    if (token !== budgetSessionToken) {
        resetBudgetSession();
        budgetSessionToken = token;
    }
    return { epoch: sessionEpoch, token };
}

function currentSession(stamp: ReturnType<typeof sessionStamp>) {
    return stamp.epoch === sessionEpoch && stamp.token === localStorage.getItem("monori_token");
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

function budgetKey(categoryId: Id, year: number, month: number) {
    return `${year}:${categoryId}:${month}`;
}

// Each optimistic transaction edit owns revisions for the fields it changes.
// A failed older request must never undo a newer edit to the same field.
let nextTxFieldRevision = 0;
let txFieldRevisions = new Map<Id, Map<keyof TransactionPatch, number>>();

let nextSplitRevision = 0;
const splitRevisions = new Map<Id, number>();

const now = () => (typeof performance !== "undefined" ? performance.now() : 0);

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

/** The currency every total is reported in — what a component needs to label a
 * number that was summed across accounts. */
export const useBaseCurrency = () =>
    useStore((s) => s.snapshot?.baseCurrency ?? s.user?.baseCurrency ?? DEFAULT_CURRENCY);

// carries on past the restored ids, so a reopened tab never collides with one
// that came back from storage
let nextTabId = restoredTabs.reduce((max, t) => Math.max(max, t.id), 0) + 1;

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
        fillGeneration = {};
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
        warming = undefined;
        let pages: Pages | undefined;
        const mutationEpoch = txMutationEpoch;
        const generation = preserveView ? fillGeneration : (fillGeneration = {});
        // Do not briefly render a prior account's hidden ledger while the new
        // snapshot is loading. The epoch also discards any old hidden request.
        const reloadHidden = get().hiddenTx !== null;
        if (!preserveView) {
            hiddenEpoch = {};
            set({ hiddenTx: null, sqlFilter: null });
        }
        try {
            if (isDemo()) {
                const [{ createDemoView }] = await Promise.all([
                    import("./demo/demoData.js"),
                    ensureKernelReady(),
                ]);
                if (request !== loadGeneration || !isDemo()) return null;
                fillGeneration = {};
                const snapshot = createDemoView(import.meta.env.MODE);
                snapshotReplacementEpoch = {};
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
                (preserveView && mutationEpoch !== txMutationEpoch)
            )
                return "Transaction list changed during refresh. Please retry.";
            checkSession();
            snapshotReplacementEpoch = {};
            const loaded = snapshot.transactions.length;
            const total = snapshot.transactionsTotal ?? loaded;
            // Commit the first rows before paging, even on a cold lazy route.
            const start = () => {
                if (generation === fillGeneration && sameSession())
                    void get().fillTransactions(
                        (fillGeneration = {}),
                        pages,
                        "staged",
                        retryRevision,
                    );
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
                    warming = warmLedger(snapshot, ownerToken);
                return null;
            }
            warming = undefined;
            if (reloadHidden) void get().loadHiddenTx();
            if (staged) return null;
        } catch (e) {
            const error = String(e);
            if (request === loadGeneration) warming = undefined;
            if (request === loadGeneration && generation === fillGeneration && !preserveView)
                set({ error, loading: false, txProgress: null, kernelPending: false });
            return error;
        } finally {
            request.pendingSnapshot = false;
        }
        const fill = get().fillTransactions((fillGeneration = {}), pages, true, retryRevision);
        // A revision retry is part of the original fill, including any edit awaiting it.
        if (!retryRevision) await fill;
        return null;
    },

    /**
     * Pull the transactions the light snapshot left out, oldest-remaining first,
     * merging each chunk into the canonical order so derived views just
     * recompute. Offsets count back from the newest row: a local insert during
     * the fill can shift them, and the id-dedupe in the merge absorbs that.
     */
    async fillTransactions(
        generation = fillGeneration,
        pages,
        native = false,
        retryRevision = true,
    ) {
        const snapshot = get().snapshot;
        if (!snapshot) return;
        let offset = snapshot.transactions.length;
        let total = snapshot.transactionsTotal ?? offset;
        if (offset >= total) {
            set({ txProgress: null });
            return;
        }
        set({ txProgress: { loaded: offset, total } });
        // chunks wait here until a flush, so a fast link doesn't re-run the
        // derived math once per chunk
        const ownerToken = localStorage.getItem("monori_token");
        const revision = revisions.get(snapshot);
        const local =
            ownerToken !== null &&
            ownerToken !== "" &&
            revision !== undefined &&
            snapshot.transactions.length === firstRows.limit &&
            peekSeed(snapshot.transactions) !== undefined &&
            localStorage.getItem("monori_ledger_storage") === "sqlite";
        if (
            local &&
            native === "staged" &&
            !location.search &&
            !get().tabs.length &&
            !get().hiddenTx
        ) {
            const index = await restoreTable(ownerToken, revision, snapshot, TX_CHUNK, async () => {
                if (generation !== fillGeneration || get().snapshot !== snapshot) return;
                await get().fillTransactions(generation, pages, true, retryRevision);
            }).catch(() => undefined);
            if (
                generation !== fillGeneration ||
                ownerToken !== localStorage.getItem("monori_token")
            )
                return;
            if (index && get().snapshot === snapshot) {
                localTables.set(snapshot, index);
                set({ txProgress: null });
                return;
            }
        }
        let published = snapshot;
        const direct =
            native !== false
                ? takeSeed(snapshot.transactions, localTables.has(snapshot))
                : undefined;
        const ledger = new LedgerFill(snapshot.transactions, total);
        const pending = new Map<Id, Transaction>();
        let flushedAt = now();
        const flush = (done: boolean) => {
            const current = requireSnapshot(get().snapshot);
            const transactions = mergeTransactions(
                current.transactions,
                Array.from(pending.values()).sort(compareTx),
            );
            ledger.commit(current.transactions, transactions, done);
            const currentTotal = current.transactionsTotal ?? current.transactions.length;
            const nextTotal = Math.max(total, currentTotal, transactions.length);
            pending.clear();
            flushedAt = now();
            set({
                snapshot: {
                    ...current,
                    transactions,
                    transactionsTotal: nextTotal,
                },
                txProgress: done ? null : { loaded: transactions.length, total: nextTotal },
            });
        };
        try {
            for (;;) {
                const queued = pages?.get(offset);
                const cached = queued && (await queued);
                if (generation !== fillGeneration) return;
                const page =
                    cached ??
                    (await api.transactions({
                        limit: TX_CHUNK,
                        offset,
                        ...(revisions.has(snapshot) ? { snapshot } : {}),
                    }));
                if (generation !== fillGeneration) return;
                if (ownerToken !== localStorage.getItem("monori_token"))
                    throw new Error("Ledger session changed");
                if (
                    direct &&
                    get().snapshot === published &&
                    revisions.get(snapshot) !== revisions.get(page)
                ) {
                    if (!retryRevision) throw new Error("Ledger changed during refresh");
                    const error = await get().load({
                        preserveView: true,
                        ledgerEntry: native === "staged",
                        retryRevision: false,
                    });
                    if (error !== null) throw new Error(error);
                    return;
                }
                if (direct) {
                    const packet = packets.get(page);
                    if (!packet || get().snapshot !== published || page.total !== total)
                        return await get().fillTransactions(generation);
                    const count = packet.count();
                    if (count !== Math.min(TX_CHUNK, total - offset))
                        throw new Error("Ledger changed during refresh");
                    packets.delete(page);
                    addReportPage(direct, packet);
                    direct.append(packet);
                    offset += count;
                    if (offset === total) {
                        if (local)
                            void saveTable(ownerToken, revision, direct, total).catch(
                                () => undefined,
                            );
                        set({
                            snapshot: nativeSnapshot(snapshot, direct, total),
                            txProgress: null,
                        });
                        return;
                    }
                    if (native === "staged") {
                        published = nativeSnapshot(snapshot, direct, total, {
                            loaded: offset,
                            current: () => offset,
                        });
                        set({ snapshot: published, txProgress: { loaded: offset, total } });
                    } else set({ txProgress: { loaded: offset, total } });
                    continue;
                }
                const rows = page.rows;
                ledger.append(page);
                offset += rows.length;
                total = Math.max(page.total, offset);
                for (const row of rows) {
                    if (!pending.has(row.id)) pending.set(row.id, row);
                }
                const loaded = requireSnapshot(get().snapshot).transactions.length + pending.size;
                const done = rows.length < TX_CHUNK || loaded >= total;
                if (done || now() - flushedAt >= TX_FLUSH_MS) flush(done);
                else set({ txProgress: { loaded, total } });
                if (done) return;
            }
        } catch (e) {
            if (generation !== fillGeneration) return;
            localTables.get(snapshot)?.fail();
            set({ txProgress: null });
            get().notify({
                title: "Failed to load older transactions",
                theme: "danger",
                content: String(e),
            });
        }
    },

    notify(toast) {
        set({ toast });
    },

    /** Optimistic budget edit: local state changes instantly, server call follows. */
    setBudget(categoryId, year, month, amount) {
        const stamp = sessionStamp();
        const key = budgetKey(categoryId, year, month);
        const revision = ++nextBudgetRevision;
        budgetRevisions.set(key, revision);
        const snapshot = requireSnapshot(get().snapshot);
        const before = snapshot.budgets.find(
            (b) => b.categoryId === categoryId && b.year === year && b.month === month,
        );
        if (!budgetBaselines.has(key)) budgetBaselines.set(key, before);
        const budgets = snapshot.budgets.filter(
            (b) => !(b.categoryId === categoryId && b.year === year && b.month === month),
        );
        if (amount !== 0) budgets.push({ categoryId, year, month, amount });
        set({ snapshot: withBudgets(snapshot, budgets) });
        if (isDemo()) return Promise.resolve();
        const write = chainedBudgetOperation(stamp, async () => {
            try {
                await api.putBudget({
                    categoryId,
                    year,
                    month,
                    amount,
                    expectedAmount: budgetBaselines.get(key)?.amount ?? 0,
                });
                assertCurrentSession(stamp);
                failedBudgetWrites.delete(key);
                budgetBaselines.set(
                    key,
                    amount === 0 ? undefined : { categoryId, year, month, amount },
                );
            } catch (error) {
                if (stamp.token === localStorage.getItem("monori_token")) {
                    failedBudgetWrites.set(key, error);
                    if (budgetRevisions.get(key) === revision) {
                        const current = requireSnapshot(get().snapshot);
                        const restored = current.budgets.filter(
                            (b) =>
                                !(
                                    b.categoryId === categoryId &&
                                    b.year === year &&
                                    b.month === month
                                ),
                        );
                        const baseline = budgetBaselines.get(key);
                        if (baseline) restored.push(baseline);
                        set({ snapshot: withBudgets(current, restored) });
                    }
                }
                throw error;
            }
        });
        write.catch((e) => {
            if (
                !(e instanceof SessionChangedError) &&
                stamp.epoch === sessionEpoch &&
                stamp.token === localStorage.getItem("monori_token")
            ) {
                set({
                    toast: { title: "Failed to save budget", theme: "danger", content: String(e) },
                });
            }
        });
        void write
            .finally(() => {
                if (stamp.epoch === sessionEpoch && budgetRevisions.get(key) === revision) {
                    budgetBaselines.delete(key);
                }
            })
            .catch(() => undefined);
        return write;
    },

    /** Copy one category's current month into every later month of the year.
     * Unlike a display-only fill, this is one bulk request, so the resulting
     * plan is persisted atomically before the grid updates. */
    async fillBudgetForward(categoryId, year, month) {
        const snapshot = requireSnapshot(get().snapshot);
        const amount =
            snapshot.budgets.find(
                (b) => b.categoryId === categoryId && b.year === year && b.month === month,
            )?.amount ?? 0;
        const cells = Array.from({ length: 12 - month }, (_, i) => ({
            categoryId,
            year,
            month: month + i + 1,
            amount,
        }));
        if (!cells.length) return 0;
        await get().setBudgets(cells);
        return cells.length;
    },

    /** Persist an explicit set of ordinary budget cells atomically. */
    async setBudgets(cells) {
        if (!cells.length) return;
        const stamp = sessionStamp();
        const revision = nextBudgetRevision;
        const current = requireSnapshot(get().snapshot);
        const key = (cell: BudgetCell) => budgetKey(cell.categoryId, cell.year, cell.month);
        const expected = new Map(current.budgets.map((b) => [key(b), b.amount]));
        const edits = cells.map((cell) => ({
            ...cell,
            expectedAmount: expected.get(key(cell)) ?? 0,
        }));
        const apply = () => {
            const snapshot = requireSnapshot(get().snapshot);
            const keys = new Set(cells.map(key));
            const budgets = snapshot.budgets.filter((b) => !keys.has(key(b)));
            for (const cell of cells) {
                if ((budgetRevisions.get(key(cell)) ?? 0) > revision) {
                    const optimistic = snapshot.budgets.find((b) => key(b) === key(cell));
                    if (optimistic) budgets.push(optimistic);
                    budgetBaselines.set(key(cell), cell.amount === 0 ? undefined : cell);
                } else if (cell.amount !== 0) budgets.push(cell);
            }
            set({ snapshot: withBudgets(snapshot, budgets) });
        };
        if (isDemo()) return apply();
        await chainedBudgetOperation(stamp, async () => {
            await api.bulkBudgets(edits);
            assertCurrentSession(stamp);
            for (const cell of cells) failedBudgetWrites.delete(key(cell));
            apply();
        });
    },

    copyBudgetYear(fromYear, toYear) {
        const stamp = sessionStamp();
        const revision = nextBudgetRevision;
        return chainedBudgetOperation(stamp, async () => {
            const failedWrite = failedBudgetWrites.values().next();
            if (failedWrite.done === false) throw failedWrite.value;

            let copied: number;
            let targetBudgets: BudgetCell[];
            if (isDemo()) {
                targetBudgets = requireSnapshot(get().snapshot)
                    .budgets.filter((b) => b.year === fromYear)
                    .map((b) => ({ ...b, year: toYear }));
                copied = targetBudgets.length;
            } else {
                const response = await api.copyBudgetYear(fromYear, toYear);
                copied = response.copied;
                targetBudgets = response.budgets;
            }

            const copiedCells = new Map(
                targetBudgets.map((b) => [budgetKey(b.categoryId, b.year, b.month), b]),
            );
            for (const [key, version] of budgetRevisions) {
                if (version > revision && key.startsWith(`${toYear}:`)) {
                    budgetBaselines.set(key, copiedCells.get(key));
                }
            }
            const changedAfterRequest = (b: BudgetCell) =>
                (budgetRevisions.get(budgetKey(b.categoryId, b.year, b.month)) ?? 0) > revision;
            const snapshot = requireSnapshot(get().snapshot);
            const budgets = snapshot.budgets.filter(
                (b) => b.year !== toYear || changedAfterRequest(b),
            );
            budgets.push(...targetBudgets.filter((b) => !changedAfterRequest(b)));
            set({ snapshot: withBudgets(snapshot, budgets) });
            return copied;
        });
    },

    setTxCategory(txId, categoryId) {
        void get().updateTransaction(txId, { categoryId: categoryId ?? null });
    },

    async addTransaction(body) {
        const snapshot = requireSnapshot(get().snapshot);
        const account = snapshot.accounts.find((candidate) => candidate.id === body.accountId);
        // canonicalize on the way in: a hand-typed " usd " must store like USD, or
        // the normalizeCurrency() checks on refunds and edits will never match it
        const currency = normalizeCurrency(body.currency ?? account?.currency);
        const row = {
            date: body.date,
            amount: body.amount,
            currency,
            baseAmount: convertAmount(
                body.amount,
                currency,
                snapshot.baseCurrency ?? DEFAULT_CURRENCY,
                snapshot.rates ?? [],
            ),
            accountAmount: convertAmount(
                body.amount,
                currency,
                account?.currency ?? currency,
                snapshot.rates ?? [],
            ),
            description: body.description ?? "",
            ...((body.card ?? "") !== "" && { card: body.card }),
            bankCategory: body.bankCategory ?? "",
            mcc: "",
            categoryId: body.categoryId ?? null,
            accountId: body.accountId,
            transferId: null,
            comment: body.comment ?? "",
            source: "manual",
        };
        let id;
        if (isDemo()) {
            id = Math.max(0, ...snapshot.transactions.map((t) => t.id)) + 1;
        } else {
            ({ id } = await api.createTx(body));
        }
        const tx = { ...row, id };
        const current = requireSnapshot(get().snapshot);
        txMutationEpoch = {};
        set({
            snapshot: {
                ...current,
                transactions: mergeTransactions(current.transactions, [tx]),
                transactionsTotal: (current.transactionsTotal ?? current.transactions.length) + 1,
            },
        });
        // Creating a row shifts every older-page offset. Restart the fill so
        // its captured total and offsets cannot overwrite or skip this insert.
        if (get().txProgress && currency === account?.currency && currency === get().baseCurrency())
            void get().fillTransactions((fillGeneration = {}));
        else if (!isDemo()) await get().load();
        return tx;
    },

    /** Edit a transaction's own fields — date, description, amount, comment.
     * Optimistic like every other ledger edit, but a failed save rolls the row
     * back: unlike a category, a wrong amount would keep every balance and
     * budget on the page lying until the next reload. A changed date moves the
     * row, so the ledger is re-sorted into canonical order. */
    async updateTransaction(txId, patch) {
        const local = get().snapshot && localTables.get(get().snapshot!);
        if (local) {
            const stamp = sessionStamp();
            await local.resume();
            if (!currentSession(stamp)) return;
        }

        const fillWasActive = get().txProgress != null;
        const valuationChanged =
            patch.amount !== undefined ||
            patch.currency !== undefined ||
            patch.accountId !== undefined ||
            patch.date !== undefined;
        const stamp = sessionStamp();
        const replacementEpoch = snapshotReplacementEpoch;
        const snapshot = requireSnapshot(get().snapshot);
        const before = snapshot.transactions.find((t) => t.id === txId);
        if (!before || (local && localTables.has(snapshot))) {
            if (local)
                get().notify({
                    title: "Transaction was not saved",
                    theme: "danger",
                    content: "Reload the transaction history and retry the edit.",
                });
            return;
        }
        if (patch.currency !== undefined)
            patch = { ...patch, currency: normalizeCurrency(patch.currency) };
        const linkedRefund = () =>
            before.refundOfId != null ||
            (before.refundIds?.length ?? 0) > 0 ||
            snapshot.transactions.some((t) => t.refundOfId === txId) ||
            get().hiddenTx?.some((t) => t.refundOfId === txId) === true;
        if (
            isDemo() &&
            patch.accountId != null &&
            isTracking(snapshot, before.accountId) !== isTracking(snapshot, patch.accountId) &&
            linkedRefund()
        ) {
            get().notify({ title: "Refunds cannot cross the budget boundary", theme: "danger" });
            return;
        }
        if (
            patch.currency !== undefined &&
            patch.currency !== transactionCurrency(snapshot, before) &&
            linkedRefund()
        ) {
            get().notify({ title: "Unlink refunds before changing currency", theme: "danger" });
            return;
        }
        if (before.refundOfId != null && patch.amount !== undefined && patch.amount <= 0) {
            set({
                toast: {
                    title: "Failed to update transaction",
                    theme: "danger",
                    content: "A linked refund must remain positive",
                },
            });
            return;
        }
        const revision = (nextTxFieldRevision += 1);
        const revisions = txFieldRevisions.get(txId) ?? new Map<keyof TransactionPatch, number>();
        const patchKeys = TRANSACTION_PATCH_KEYS.filter((key) => patch[key] !== undefined);
        patchKeys.forEach((key) => revisions.set(key, revision));
        txFieldRevisions.set(txId, revisions);
        const refundCategories =
            patch.categoryId === undefined
                ? new Map<number, Id | null>()
                : new Map(
                      snapshot.transactions
                          .filter((transaction) => transaction.refundOfId === txId)
                          .map((transaction) => [transaction.id, transaction.categoryId]),
                  );
        const rows = snapshot.transactions.map((transaction) => {
            if (refundCategories.has(transaction.id))
                return { ...transaction, categoryId: patch.categoryId ?? null };
            if (transaction.id !== txId) return transaction;
            const updated = { ...transaction, ...patch };
            if (!isDemo() || !valuationChanged) return updated;
            const account = snapshot.accounts.find(
                (candidate) => candidate.id === updated.accountId,
            );
            const currency = patch.currency ?? transactionCurrency(snapshot, transaction);
            return {
                ...updated,
                currency,
                baseAmount: convertAmount(
                    updated.amount,
                    currency,
                    snapshot.baseCurrency ?? DEFAULT_CURRENCY,
                    snapshot.rates ?? [],
                ),
                accountAmount: convertAmount(
                    updated.amount,
                    currency,
                    account?.currency ?? currency,
                    snapshot.rates ?? [],
                ),
            };
        });
        rows.sort(compareTx);
        set({ snapshot: { ...snapshot, transactions: rows } });
        if (isDemo()) return;
        try {
            await chainedPatchTx(
                txId,
                patch.categoryId === null ? { ...patch, categoryId: 0 } : patch,
            );
            if (stamp.epoch !== sessionEpoch) return;
            if (replacementEpoch !== snapshotReplacementEpoch) {
                const current = requireSnapshot(get().snapshot);
                const saved = Object.fromEntries(
                    patchKeys
                        .filter((key) => revisions.get(key) === revision)
                        .filter(
                            (key) =>
                                key !== "categoryId" ||
                                patch.categoryId === null ||
                                current.categories.some(
                                    (category) => category.id === patch.categoryId,
                                ),
                        )
                        .map((key) => [key, patch[key]]),
                );
                const transactions = current.transactions.map((transaction) => {
                    if (transaction.id === txId) return { ...transaction, ...saved };
                    if ("categoryId" in saved && transaction.refundOfId === txId)
                        return { ...transaction, categoryId: patch.categoryId ?? null };
                    return transaction;
                });
                set({ snapshot: { ...current, transactions: transactions.sort(compareTx) } });
                if (get().txProgress) void get().fillTransactions((fillGeneration = {}));
            }
            if (
                (valuationChanged &&
                    (before.baseAmount != null ||
                        before.accountAmount != null ||
                        patch.currency !== undefined)) ||
                (!fillWasActive && patch.hidden !== undefined)
            )
                await get().load();
        } catch (e) {
            if (stamp.epoch !== sessionEpoch) return;
            set({
                toast: {
                    title: "Failed to update transaction",
                    theme: "danger",
                    content: String(e),
                },
            });
            if (replacementEpoch !== snapshotReplacementEpoch) return;
            const cur = requireSnapshot(get().snapshot);
            const undo = Object.fromEntries(
                patchKeys
                    .filter((key) => revisions.get(key) === revision)
                    .map((key) => [key, before[key]]),
            );
            const back = cur.transactions
                .map((transaction) => {
                    if (transaction.id === txId) return { ...transaction, ...undo };
                    const categoryId = refundCategories.get(transaction.id);
                    if (
                        categoryId === undefined ||
                        revisions.get("categoryId") !== revision ||
                        transaction.refundOfId !== txId
                    )
                        return transaction;
                    return { ...transaction, categoryId };
                })
                .sort(compareTx);
            set({
                snapshot: { ...cur, transactions: back },
            });
        } finally {
            patchKeys.forEach((key) => {
                if (revisions.get(key) === revision) revisions.delete(key);
            });
            if (!revisions.size) txFieldRevisions.delete(txId);
        }
    },

    async replaceTransactionSplits(txId, parts) {
        const snapshot = requireSnapshot(get().snapshot);
        const before = snapshot.transactions.find((transaction) => transaction.id === txId);
        if (!before) return;
        const optimistic = parts.map((part, index) => ({ id: `new-${index}`, ...part }));
        const update = (splits: TransactionSplit[]) =>
            snapshot.transactions.map((transaction) =>
                transaction.id === txId
                    ? {
                          ...transaction,
                          categoryId: splits.length ? null : transaction.categoryId,
                          splits,
                      }
                    : transaction,
            );
        set({ snapshot: { ...snapshot, transactions: update(optimistic) } });
        if (isDemo()) return optimistic;
        const revision = ++nextSplitRevision;
        splitRevisions.set(txId, revision);
        try {
            const result = await api.replaceTxSplits(txId, parts);
            if (splitRevisions.get(txId) !== revision) return result.splits;
            const current = requireSnapshot(get().snapshot);
            set({
                snapshot: {
                    ...current,
                    transactions: current.transactions.map((transaction) =>
                        transaction.id === txId
                            ? {
                                  ...transaction,
                                  categoryId: result.splits.length ? null : transaction.categoryId,
                                  splits: result.splits,
                              }
                            : transaction,
                    ),
                },
            });
            return result.splits;
        } catch (error) {
            if (splitRevisions.get(txId) === revision) {
                const current = requireSnapshot(get().snapshot);
                set({
                    snapshot: {
                        ...current,
                        transactions: current.transactions.map((transaction) =>
                            transaction.id === txId
                                ? {
                                      ...transaction,
                                      categoryId: before.categoryId,
                                      splits: before.splits ?? [],
                                  }
                                : transaction,
                        ),
                    },
                });
            }
            throw error;
        } finally {
            if (splitRevisions.get(txId) === revision) splitRevisions.delete(txId);
        }
    },

    async refundSuggestions(txId, includeAll = false, sourceUid) {
        const snapshot = requireSnapshot(get().snapshot);
        if (!isDemo()) {
            const result =
                sourceUid !== undefined
                    ? await api.refundSuggestions(txId, includeAll, sourceUid)
                    : await api.refundSuggestions(txId, includeAll);
            return result.rows;
        }
        const refund = snapshot.transactions.find((transaction) => transaction.id === txId);
        if (
            !refund ||
            refund.amount <= 0 ||
            refund.transferId != null ||
            (refund.splits?.length ?? 0) > 0
        )
            return [];
        const eligible = refundTargets(snapshot, refund);
        const [merchant, ...keys] = refundMerchantKeys([
            refund.description,
            ...snapshot.transactions.map((t) => t.description),
        ]);
        return snapshot.transactions
            .filter(
                (transaction, index) =>
                    eligible[transaction.id] !== undefined &&
                    (includeAll ||
                        transaction.id === refund.refundOfId ||
                        (merchant !== "" && keys[index] === merchant) ||
                        -transaction.amount === refund.amount),
            )
            .map((t) =>
                t.splits
                    ? {
                          ...t,
                          splits: t.splits.filter((p) =>
                              eligible[t.id]!.includes(p.uid ?? String(p.id)),
                          ),
                      }
                    : t,
            )
            .reverse();
    },

    async linkRefund(txId, originalId, partUid, source) {
        const stamp = sessionStamp();
        const replacementEpoch = snapshotReplacementEpoch;
        return chainedRefundMutation(txId, async () => {
            if (stamp.epoch !== sessionEpoch || replacementEpoch !== snapshotReplacementEpoch)
                return;
            const before = requireSnapshot(get().snapshot);
            const refund = before.transactions.find((transaction) => transaction.id === txId);
            if (!refund) throw new Error("Refund transaction no longer exists");
            if (source) {
                if (source.uid == null || isDemo()) throw new Error("Select a saved split part");
                await api.linkRefund(txId, originalId, partUid, source);
                if (stamp.epoch !== sessionEpoch) return;
                const error = await get().load({ preserveView: true });
                if (error !== null)
                    get().notify({
                        title: "Refund saved. Reload to refresh transactions.",
                        content: error,
                        theme: "danger",
                    });
                return;
            }
            let refundOfId = originalId;
            let refundPartId = partUid ?? null;
            let categoryId: Id | null;
            if (isDemo()) {
                const original = before.transactions.find((t) => t.id === originalId);
                if (!original) throw new Error("Purchase no longer exists");
                if (partUid === undefined) categoryId = original.categoryId ?? null;
                else {
                    const part = original.splits?.find((p) => (p.uid ?? String(p.id)) === partUid);
                    if (!part) throw new Error("Split part no longer exists");
                    categoryId = part.categoryId;
                }
                const eligible = refundTargets(before, refund)[originalId];
                if (eligible?.includes(refundPartId) !== true)
                    throw new Error("Purchase no longer eligible for this refund");
            } else {
                const result =
                    partUid === undefined
                        ? await api.linkRefund(txId, originalId)
                        : await api.linkRefund(txId, originalId, partUid);
                categoryId = result.categoryId;
                refundOfId = result.refundOfId;
                refundPartId = result.refundPartId ?? null;
            }
            if (stamp.epoch !== sessionEpoch || replacementEpoch !== snapshotReplacementEpoch)
                return;
            set((state) => {
                const current = requireSnapshot(state.snapshot);
                const updateRows = (rows: Transaction[]) =>
                    rows.map((transaction) => {
                        if (transaction.id === txId)
                            return {
                                ...transaction,
                                refundOfId,
                                refundPartId,
                                categoryId,
                            };
                        const withoutRefund = (transaction.refundIds ?? []).filter(
                            (refundId) => refundId !== txId,
                        );
                        if (transaction.id === refundOfId)
                            return { ...transaction, refundIds: [...withoutRefund, txId] };
                        return withoutRefund.length !== (transaction.refundIds ?? []).length
                            ? { ...transaction, refundIds: withoutRefund }
                            : transaction;
                    });
                return {
                    snapshot: {
                        ...current,
                        transactions: updateRows(current.transactions),
                    },
                    hiddenTx: state.hiddenTx == null ? null : updateRows(state.hiddenTx),
                };
            });
        });
    },

    async unlinkRefund(txId) {
        const stamp = sessionStamp();
        const replacementEpoch = snapshotReplacementEpoch;
        return chainedRefundMutation(txId, async () => {
            if (stamp.epoch !== sessionEpoch || replacementEpoch !== snapshotReplacementEpoch)
                return;
            const result = isDemo() ? { categoryId: null } : await api.unlinkRefund(txId);
            if (stamp.epoch !== sessionEpoch || replacementEpoch !== snapshotReplacementEpoch)
                return;
            set((state) => {
                const current = requireSnapshot(state.snapshot);
                const updateRows = (rows: Transaction[]) =>
                    rows.map((transaction) =>
                        transaction.id === txId
                            ? {
                                  ...transaction,
                                  refundOfId: null,
                                  refundPartId: null,
                                  categoryId: result.categoryId,
                              }
                            : (transaction.refundIds ?? []).includes(txId)
                              ? {
                                    ...transaction,
                                    refundIds: transaction.refundIds!.filter(
                                        (refundId) => refundId !== txId,
                                    ),
                                }
                              : transaction,
                    );
                return {
                    snapshot: {
                        ...current,
                        transactions: updateRows(current.transactions),
                    },
                    hiddenTx: state.hiddenTx == null ? null : updateRows(state.hiddenTx),
                };
            });
        });
    },

    async bulkTransactions(action, ids, expected) {
        const selected = new Set(ids);
        if (!isDemo()) {
            const stamp = sessionStamp();
            const request = Promise.allSettled(
                ids.flatMap((id) => txPatchChain.get(id) ?? []),
            ).then(() => {
                assertCurrentSession(stamp);
                return api.bulkTransactions(action, ids, expected);
            });
            const [result] = await Promise.all([
                request,
                ...ids.map((id) => trackTxMutation(id, request)),
            ]);
            assertCurrentSession(stamp);
            if (result.affected !== selected.size) {
                const error = await get().load({ preserveView: true });
                throw new Error(
                    `Updated ${result.affected} of ${selected.size} transactions. ${error ?? "Refresh to check the selection."}`,
                );
            }
        }
        const snapshot = requireSnapshot(get().snapshot);
        const hiddenTx = get().hiddenTx;
        if (
            action === "unhide" &&
            snapshot.transactions.length <
                (snapshot.transactionsTotal ?? snapshot.transactions.length)
        ) {
            const error = await get().load({ preserveView: true });
            if (error !== null)
                throw new Error(`Transactions restored, but refresh failed: ${error}`);
            return;
        }
        if (action === "delete") {
            set(removeTransactions(snapshot, hiddenTx, selected));
        } else {
            const hide = action === "hide";
            const visible = snapshot.transactions;
            const hidden = hiddenTx ?? [];
            const source = hide ? visible : hidden;
            const moved = source
                .filter((t) => selected.has(t.id))
                .map((t) => ({ ...t, hidden: hide }));
            const remaining = source.filter((t) => !selected.has(t.id));
            set({
                snapshot: {
                    ...snapshot,
                    transactions: hide ? remaining : mergeTransactions(visible, moved),
                    transactionsTotal: Math.max(
                        0,
                        (snapshot.transactionsTotal ?? visible.length) +
                            (hide ? -moved.length : moved.length),
                    ),
                },
                hiddenTx: hide ? mergeTransactions(hidden, moved) : remaining,
            });
        }
        if (get().txProgress) void get().fillTransactions((fillGeneration = {}));
    },
    /** Delete a transaction for good. Also rolls back on failure, for the same
     * reason: a row that vanished from the ledger but not from the server would
     * quietly skew every total until a reload brought it back. */
    async deleteTransaction(txId) {
        const snapshot = requireSnapshot(get().snapshot);
        const gone = snapshot.transactions.find((t) => t.id === txId);
        if (!gone) return false;
        const epoch = sessionEpoch;
        const replacement = snapshotReplacementEpoch;
        const hiddenBefore = get().hiddenTx;
        set(removeTransactions(snapshot, hiddenBefore, new Set([txId])));
        if (isDemo()) return true;
        try {
            await api.deleteTx(txId);
            return true;
        } catch (e) {
            if (epoch !== sessionEpoch || replacement !== snapshotReplacementEpoch) return false;
            set((state) => {
                const current = requireSnapshot(state.snapshot);
                const hidden = state.hiddenTx ?? [];
                const currentById = new Map(
                    [...current.transactions, ...hidden].map((transaction) => [
                        transaction.id,
                        transaction,
                    ]),
                );
                const previousCredits = new Map(
                    [...snapshot.transactions, ...(hiddenBefore ?? [])]
                        .filter((row) => row.refundOfId === gone.id)
                        .map((row) => [row.id, row]),
                );
                const restoredRefundIds = [
                    ...new Set([...(gone.refundIds ?? []), ...previousCredits.keys()]),
                ].filter((refundId) => currentById.get(refundId)?.refundOfId == null);
                const restoredGone = { ...gone, refundIds: restoredRefundIds };
                const repairRows = (rows: Transaction[]) =>
                    rows.map((transaction) => {
                        if (transaction.id === gone.refundOfId)
                            return {
                                ...transaction,
                                refundIds: [
                                    ...new Set([...(transaction.refundIds ?? []), gone.id]),
                                ],
                            };
                        if (
                            restoredRefundIds.includes(transaction.id) &&
                            transaction.refundOfId == null
                        ) {
                            const previous = previousCredits.get(transaction.id);
                            if (!previous) return { ...transaction, refundOfId: gone.id };
                            return {
                                ...transaction,
                                refundOfId: gone.id,
                                refundPartId: previous.refundPartId ?? null,
                                categoryId: transaction.categoryId ?? previous.categoryId,
                            };
                        }
                        return transaction;
                    });
                return {
                    snapshot: {
                        ...current,
                        transactions: mergeTransactions(repairRows(current.transactions), [
                            restoredGone,
                        ]),
                        transactionsTotal: current.transactionsTotal! + 1,
                    },
                    hiddenTx: state.hiddenTx == null ? null : repairRows(state.hiddenTx),
                    toast: {
                        title: "Failed to delete transaction",
                        theme: "danger",
                        content: String(e),
                    },
                };
            });
            return false;
        }
    },

    /** Hidden transactions live outside the snapshot on purpose: nothing in
     * the app (budgets, analytics, balances) can see them by accident. null
     * until the transactions page first asks for them. */
    hiddenTx: null,

    async loadHiddenTx() {
        if (isDemo()) {
            if (!get().hiddenTx) set({ hiddenTx: [] });
            return;
        }
        sessionStamp();
        const epoch = (hiddenRequest = hiddenEpoch = {});
        const mutationEpoch = txMutationEpoch;
        try {
            let rows: Transaction[] = [];
            for (;;) {
                const page = await api.hiddenTx(rows.length);
                if (epoch !== hiddenEpoch) return;
                if (mutationEpoch !== txMutationEpoch) return await get().loadHiddenTx();
                rows.push(...page.rows);
                if (rows.length >= page.total || page.rows.length === 0) break;
            }
            for (const [id, visibility] of hiddenRevisions) {
                const existing = rows.find((row) => row.id === id);
                rows = rows.filter((row) => row.id !== id);
                if (visibility.revision.hidden) {
                    const row =
                        existing ??
                        requireSnapshot(get().snapshot).transactions.find(
                            (transaction) => transaction.id === id,
                        ) ??
                        visibility.revision.row;
                    rows.push({ ...row, hidden: true });
                }
            }
            set({ hiddenTx: rows.sort(compareTx) });
        } catch (e) {
            if (epoch !== hiddenEpoch) return;
            set({
                toast: {
                    title: "Failed to load hidden transactions",
                    theme: "danger",
                    content: String(e),
                },
            });
        } finally {
            if (hiddenRequest === epoch) hiddenRequest = null;
        }
    },

    hideTx(txId, describeError = String) {
        const stamp = sessionStamp();
        const replacementEpoch = snapshotReplacementEpoch;
        const { hiddenTx } = get();
        const snapshot = requireSnapshot(get().snapshot);
        const t = snapshot.transactions.find((x) => x.id === txId);
        if (!t) return;
        const revision = { hidden: true, row: t };
        const visibility = hiddenRevisions.get(txId) ?? { revision, confirmedHidden: false };
        visibility.revision = revision;
        hiddenRevisions.set(txId, visibility);
        set({
            snapshot: {
                ...snapshot,
                transactions: snapshot.transactions.filter((x) => x.id !== txId),
                transactionsTotal: Math.max(0, (snapshot.transactionsTotal ?? 1) - 1),
            },
            hiddenTx: [
                ...(hiddenTx ?? []).filter((row) => row.id !== txId),
                { ...t, hidden: true },
            ].sort(compareTx),
        });
        if (isDemo()) {
            hiddenRevisions.delete(txId);
            return;
        }
        void (async () => {
            try {
                await chainedPatchTx(txId, { hidden: true });
                if (
                    stamp.token !== localStorage.getItem("monori_token") ||
                    hiddenRevisions.get(txId) !== visibility
                )
                    return;
                visibility.confirmedHidden = true;
                if (visibility.revision !== revision) return;
                const current = requireSnapshot(get().snapshot);
                const currentRow = current.transactions.find((row) => row.id === txId);
                if (currentRow) {
                    set({
                        snapshot: {
                            ...current,
                            transactions: current.transactions.filter((row) => row.id !== txId),
                            transactionsTotal:
                                (current.transactionsTotal ?? current.transactions.length) - 1,
                        },
                        hiddenTx: [
                            ...(get().hiddenTx ?? []).filter((row) => row.id !== txId),
                            { ...currentRow, hidden: true },
                        ].sort(compareTx),
                    });
                } else if (
                    replacementEpoch !== snapshotReplacementEpoch &&
                    current.transactions.length <
                        (current.transactionsTotal ?? current.transactions.length)
                ) {
                    const error = await get().load({ preserveView: true });
                    if (
                        error !== null &&
                        hiddenRevisions.get(txId) === visibility &&
                        visibility.revision === revision
                    )
                        get().notify({
                            title: "Transaction hidden, but refresh failed",
                            theme: "warning",
                            content: `${error} Reload the page to refresh transactions.`,
                        });
                    return;
                }
                if (get().txProgress) void get().fillTransactions((fillGeneration = {}));
            } catch (e) {
                if (
                    hiddenRevisions.get(txId) === visibility &&
                    visibility.revision === revision &&
                    stamp.token === localStorage.getItem("monori_token")
                ) {
                    const current = requireSnapshot(get().snapshot);
                    if (replacementEpoch !== snapshotReplacementEpoch) {
                        const hidden = get().hiddenTx;
                        set({
                            hiddenTx:
                                hidden === null
                                    ? null
                                    : current.transactions.some(
                                            (transaction) => transaction.id === txId,
                                        ) || !visibility.confirmedHidden
                                      ? hidden.filter((transaction) => transaction.id !== txId)
                                      : hidden,
                            toast: {
                                title: "Failed to hide transaction",
                                theme: "danger",
                                content: describeError(e),
                            },
                        });
                        hiddenRevisions.delete(txId);
                        await get().loadHiddenTx();
                        return;
                    }
                    set({
                        ...(!visibility.confirmedHidden
                            ? {
                                  snapshot: {
                                      ...current,
                                      transactions: mergeTransactions(current.transactions, [t]),
                                      transactionsTotal: (current.transactionsTotal ?? 0) + 1,
                                  },
                                  hiddenTx: (get().hiddenTx ?? []).filter((row) => row.id !== txId),
                              }
                            : {}),
                        toast: {
                            title: "Failed to hide transaction",
                            theme: "danger",
                            content: describeError(e),
                        },
                    });
                }
            } finally {
                if (hiddenRevisions.get(txId) === visibility && visibility.revision === revision)
                    hiddenRevisions.delete(txId);
            }
        })();
    },

    unhideTx(txId, describeError = String) {
        const stamp = sessionStamp();
        let replacementEpoch = snapshotReplacementEpoch;
        const { hiddenTx } = get();
        const snapshot = requireSnapshot(get().snapshot);
        const t = (hiddenTx ?? []).find((x) => x.id === txId);
        if (!t || !hiddenTx) return;
        const revision = { hidden: false, row: t };
        const visibility = hiddenRevisions.get(txId) ?? { revision, confirmedHidden: true };
        visibility.revision = revision;
        hiddenRevisions.set(txId, visibility);
        set({
            snapshot: {
                ...snapshot,
                transactions: mergeTransactions(snapshot.transactions, [{ ...t, hidden: false }]),
                transactionsTotal: (snapshot.transactionsTotal ?? 0) + 1,
            },
            hiddenTx: hiddenTx.filter((x) => x.id !== txId),
        });
        if (isDemo()) {
            hiddenRevisions.delete(txId);
            return;
        }
        let rollbackRow = t;
        void (async () => {
            try {
                await chainedPatchTx(txId, () => {
                    replacementEpoch = snapshotReplacementEpoch;
                    rollbackRow =
                        requireSnapshot(get().snapshot).transactions.find(
                            (row) => row.id === txId,
                        ) ?? t;
                    return { hidden: false };
                });
                if (
                    stamp.token !== localStorage.getItem("monori_token") ||
                    hiddenRevisions.get(txId) !== visibility
                )
                    return;
                visibility.confirmedHidden = false;
                if (visibility.revision !== revision) return;
                const current = requireSnapshot(get().snapshot);
                if (
                    current.transactions.length <
                    (current.transactionsTotal ?? current.transactions.length)
                ) {
                    const error = await get().load({ preserveView: true });
                    if (
                        error !== null &&
                        hiddenRevisions.get(txId) === visibility &&
                        visibility.revision === revision
                    )
                        get().notify({
                            title: "Transaction restored, but refresh failed",
                            theme: "warning",
                            content: `${error} Reload the page to refresh transactions.`,
                        });
                    return;
                }
                if (!current.transactions.some((row) => row.id === txId)) {
                    set({
                        snapshot: {
                            ...current,
                            transactions: mergeTransactions(current.transactions, [
                                { ...rollbackRow, hidden: false },
                            ]),
                            transactionsTotal:
                                (current.transactionsTotal ?? current.transactions.length) + 1,
                        },
                    });
                }
                if (get().txProgress) void get().fillTransactions((fillGeneration = {}));
            } catch (e) {
                if (
                    hiddenRevisions.get(txId) === visibility &&
                    visibility.revision === revision &&
                    stamp.token === localStorage.getItem("monori_token")
                ) {
                    const current = requireSnapshot(get().snapshot);
                    if (replacementEpoch !== snapshotReplacementEpoch) {
                        const hidden = get().hiddenTx;
                        set({
                            hiddenTx:
                                hidden === null
                                    ? null
                                    : current.transactions.some(
                                            (transaction) => transaction.id === txId,
                                        ) || !visibility.confirmedHidden
                                      ? hidden
                                      : mergeTransactions(hidden, [
                                            { ...rollbackRow, hidden: true },
                                        ]),
                            toast: {
                                title: "Failed to unhide transaction",
                                theme: "danger",
                                content: describeError(e),
                            },
                        });
                        hiddenRevisions.delete(txId);
                        await get().loadHiddenTx();
                        return;
                    }
                    set({
                        ...(visibility.confirmedHidden
                            ? {
                                  snapshot: {
                                      ...current,
                                      transactions: current.transactions.filter(
                                          (row) => row.id !== txId,
                                      ),
                                      transactionsTotal: Math.max(
                                          0,
                                          (current.transactionsTotal ?? 1) - 1,
                                      ),
                                  },
                                  hiddenTx: [
                                      ...(get().hiddenTx ?? []),
                                      { ...rollbackRow, hidden: true },
                                  ].sort(compareTx),
                              }
                            : {}),
                        toast: {
                            title: "Failed to unhide transaction",
                            theme: "danger",
                            content: describeError(e),
                        },
                    });
                }
            } finally {
                if (hiddenRevisions.get(txId) === visibility && visibility.revision === revision)
                    hiddenRevisions.delete(txId);
            }
        })();
    },

    setTxAccount(txId, accountId) {
        void get().updateTransaction(txId, { accountId });
    },

    /** The currency every total on screen is expressed in. */
    baseCurrency() {
        return get().snapshot?.baseCurrency ?? get().user?.baseCurrency ?? DEFAULT_CURRENCY;
    },

    /** Rubles per unit, as of the snapshot — what the client needs to convert
     * the money that has no transaction behind it (opening balances). */
    rates() {
        return get().snapshot?.rates ?? [];
    },

    /**
     * Report in a different currency.
     *
     * Every stored `baseAmount` is a function of this setting, so the server
     * reprices the whole ledger and the snapshot is reloaded rather than
     * patched — there is no local shortcut that would be correct.
     */
    async setBaseCurrency(code) {
        if (isDemo()) {
            // the demo has no server to reprice for it, so it does the same
            // work locally — relabelling without reconverting would show ruble
            // totals wearing a lari sign
            const snapshot = requireSnapshot(get().snapshot);
            const reprice = (t: Transaction) => ({
                ...t,
                baseAmount: convertAmount(
                    t.amount,
                    transactionCurrency(snapshot, t),
                    code,
                    snapshot.rates ?? [],
                ),
            });
            set({
                hiddenTx: get().hiddenTx?.map(reprice) ?? null,
                snapshot: {
                    ...snapshot,
                    baseCurrency: code,
                    transactions: snapshot.transactions.map(reprice),
                    accounts: snapshot.accounts.map((account) => ({
                        ...account,
                        openingBaseAmount: convertAmount(
                            account.openingBalance ?? 0,
                            account.currency,
                            code,
                            snapshot.rates ?? [],
                        ),
                    })),
                    budgets: snapshot.budgets.map((budget) => ({
                        ...budget,
                        amount: convertAmount(
                            budget.amount,
                            snapshot.baseCurrency ?? DEFAULT_CURRENCY,
                            code,
                            snapshot.rates ?? [],
                        ),
                    })),
                    categories: snapshot.categories.map((category) => ({
                        ...category,
                        goalTarget:
                            category.goalTarget == null
                                ? null
                                : convertAmount(
                                      category.goalTarget,
                                      snapshot.baseCurrency ?? DEFAULT_CURRENCY,
                                      code,
                                      snapshot.rates ?? [],
                                  ),
                    })),
                },
            });
            return;
        }
        const user = await api.authPatchMe({ baseCurrency: code });
        set({ user });
        await get().load();
    },

    /** Pull fresh rates from the central bank, optionally catching up on the
     * last `days` of them, then reload what they repriced. */
    async refreshRates(days = 0) {
        const result = await api.refreshRates(days);
        await get().load();
        return result;
    },

    /** Correct one rate by hand — for the day a bank converted at its own. */
    async setRate(code, rubPerUnit, day = null) {
        const result = await api.setRate(code, { rubPerUnit, day });
        await get().load();
        return result;
    },

    async createAccount(body) {
        const stamp = sessionStamp();
        const id = isDemo()
            ? Math.max(0, ...requireSnapshot(get().snapshot).accounts.map((a) => a.id)) + 1
            : (await api.createAccount(body)).id;
        assertCurrentSession(stamp);
        const snapshot = requireSnapshot(get().snapshot);
        if (snapshot.accounts.some((row) => row.id === id)) return id;
        const accounts = [
            ...snapshot.accounts,
            {
                id,
                name: body.name,
                type: body.type ?? "other",
                offBudget: body.offBudget ?? false,
                icon: body.icon ?? "wallet",
                color: body.color ?? "#5b6472",
                iconImage: body.iconImage == null || body.iconImage === "" ? null : body.iconImage,
                currency: body.currency ?? "RUB",
                sort: 1e9,
                archived: false,
                openingBalance: body.openingBalance ?? 0,
                openingBaseAmount: convertAmount(
                    body.openingBalance ?? 0,
                    body.currency ?? DEFAULT_CURRENCY,
                    snapshot.baseCurrency ?? DEFAULT_CURRENCY,
                    snapshot.rates ?? [],
                ),
                openingDate: body.openingDate ?? null,
            },
        ];
        set({ snapshot: { ...snapshot, accounts } });
        if (!isDemo()) await get().load();
        return id;
    },

    async patchAccount(id, patch) {
        const snapshot = requireSnapshot(get().snapshot);
        if (
            patch.offBudget !== undefined &&
            isTracking(snapshot, id) !== patch.offBudget &&
            hasAccountHistory(snapshot, get().hiddenTx, id)
        ) {
            throw new Error("Budget participation cannot change after transactions exist");
        }
        if (!isDemo()) {
            await api.patchAccount(id, patch);
            await get().load();
            return;
        }
        const accounts = snapshot.accounts.map((account) => {
            if (account.id !== id) return account;
            const updated = { ...account, ...patch };
            return {
                ...updated,
                openingBaseAmount: convertAmount(
                    updated.openingBalance ?? 0,
                    updated.currency,
                    snapshot.baseCurrency ?? DEFAULT_CURRENCY,
                    snapshot.rates ?? [],
                ),
            };
        });
        const account = accounts.find((candidate) => candidate.id === id);
        const reprice = (t: Transaction) =>
            t.accountId === id && account ? moveToAccount(snapshot, t, id, account.currency) : t;
        set({
            hiddenTx: get().hiddenTx?.map(reprice) ?? null,
            snapshot: { ...snapshot, accounts, transactions: snapshot.transactions.map(reprice) },
        });
    },

    async deleteAccount(id, reassignTo) {
        const before = requireSnapshot(get().snapshot);
        if (hasAccountHistory(before, get().hiddenTx, id)) {
            if (reassignTo == null)
                throw new Error("Choose an account for the existing transactions");
            if (isTracking(before, id) !== isTracking(before, reassignTo)) {
                throw new Error("Cannot reassign transactions across the budget boundary");
            }
            if (isDemo()) {
                const transactions = [...before.transactions, ...(get().hiddenTx ?? [])];
                const sourceTransfers = new Set(
                    transactions
                        .filter((t) => t.accountId === id && t.transferId != null)
                        .map((t) => t.transferId),
                );
                if (
                    transactions.some(
                        (t) => t.accountId === reassignTo && sourceTransfers.has(t.transferId),
                    )
                ) {
                    throw new Error("Split transfers between these accounts first");
                }
            }
        }
        if (!isDemo()) {
            await api.deleteAccount(id, reassignTo);
            await get().load();
            return;
        }
        const snapshot = requireSnapshot(get().snapshot);
        const reassign = (t: Transaction) =>
            t.accountId === id && reassignTo != null ? moveToAccount(snapshot, t, reassignTo) : t;
        set({
            hiddenTx: get().hiddenTx?.map(reassign) ?? null,
            snapshot: {
                ...snapshot,
                accounts: snapshot.accounts.filter((a) => a.id !== id),
                transactions: snapshot.transactions.map(reassign),
            },
        });
    },

    async reconcileHistory(id) {
        if (!isDemo()) return api.reconcileHistory(id);
        const snapshot = requireSnapshot(get().snapshot);
        return snapshot.demoReconciles?.[id] ?? [];
    },

    async reconcileAccount(id, actualBalance) {
        if (isDemo()) {
            const snapshot = requireSnapshot(get().snapshot);
            const account = snapshot.accounts.find((candidate) => candidate.id === id);
            // The sandbox also supports a first adjustment before account setup.
            const ledger = account
                ? snapshot
                : { accounts: [{ id, openingBalance: 0 }], transactions: [] };
            const result = balances(ledger, { [id]: actualBalance })[id];
            const { accepted, delta: adjustment } = z
                .object({ accepted: z.string(), delta: z.string() })
                .parse(result);
            const balance = minor(accepted);
            const delta = minor(adjustment);
            let transactions = snapshot.transactions;
            let adjustmentTxId: Id | null = null;
            if (delta !== 0) {
                const nextId = Math.max(0, ...snapshot.transactions.map((t) => t.id)) + 1;
                const tx = {
                    id: nextId,
                    date: new Date().toISOString().slice(0, 19),
                    amount: delta,
                    currency: account?.currency ?? DEFAULT_CURRENCY,
                    baseAmount: convertAmount(
                        delta,
                        account?.currency ?? DEFAULT_CURRENCY,
                        snapshot.baseCurrency ?? DEFAULT_CURRENCY,
                        snapshot.rates ?? [],
                    ),
                    accountAmount: delta,
                    description: "Reconcile adjustment",
                    bankCategory: "",
                    mcc: "",
                    categoryId: null,
                    accountId: id,
                    transferId: null,
                    comment: "",
                    source: "adjustment",
                };
                transactions = [...transactions, tx];
                adjustmentTxId = nextId;
            }
            const history = snapshot.demoReconciles?.[id] ?? [];
            const event = {
                id: (history[0]?.id ?? 0) + 1,
                createdAt: new Date().toISOString(),
                computedBalance: balance,
                actualBalance,
                delta,
                adjustmentTxId,
            };
            set({
                snapshot: {
                    ...snapshot,
                    transactions,
                    demoReconciles: {
                        ...snapshot.demoReconciles,
                        [id]: [event, ...history].slice(0, 50),
                    },
                },
            });
            return { delta };
        }
        const res = await api.reconcileAccount(id, actualBalance);
        await get().load();
        return res;
    },

    async convertToTransfer(txId, accountId, categoryId) {
        if (!isDemo()) {
            const stamp = sessionStamp();
            const pending = txPatchChain.get(txId);
            const convert = async () => {
                await pending;
                assertCurrentSession(stamp);
                const { transferId } = await api.convertToTransfer(txId, accountId, categoryId);
                assertCurrentSession(stamp);
                const refreshError = await get().load({ preserveView: true });
                return { transferId, refreshError };
            };
            return trackTxMutation(txId, convert());
        }
        const snapshot = requireSnapshot(get().snapshot);
        const original = snapshot.transactions.find((t) => t.id === txId);
        if (
            !original ||
            original.amount === 0 ||
            original.source === "adjustment" ||
            original.transferId != null ||
            (original.splits?.length ?? 0) > 0 ||
            original.refundOfId != null ||
            (original.refundIds?.length ?? 0) > 0 ||
            original.accountId === accountId ||
            !snapshot.accounts.some((a) => a.id === accountId && !a.archived)
        )
            throw new Error("This transaction cannot become a transfer");
        const id =
            Math.max(
                0,
                ...snapshot.transactions.map((t) => t.id),
                ...(get().hiddenTx ?? []).map((t) => t.id),
            ) + 1;
        const transferId = `demo-convert-${id}`;
        const budgetLeg = transferBudgetCategory(
            snapshot,
            Math.sign(original.amount) === 1 ? accountId : original.accountId,
            Math.sign(original.amount) === 1 ? original.accountId : accountId,
            categoryId ?? (isTracking(snapshot, original.accountId) ? null : original.categoryId),
        );
        const currency = snapshot.accounts.find((a) => a.id === accountId)!.currency;
        const amount = convertAmount(
            -original.amount,
            transactionCurrency(snapshot, original),
            currency,
            get().rates(),
        );
        if (amount === 0) throw new Error("Opposite transfer amount rounds to zero");
        const paired: Transaction = {
            id,
            accountId,
            amount,
            currency,
            accountAmount: amount,
            baseAmount: convertAmount(amount, currency, get().baseCurrency(), get().rates()),
            date: original.date,
            description: "Transfer",
            bankCategory: "",
            categoryId: budgetLeg?.accountId === accountId ? budgetLeg.categoryId : null,
            transferId,
            comment: original.comment,
            source: "transfer",
        };
        set({
            snapshot: {
                ...snapshot,
                transactionsTotal: (snapshot.transactionsTotal ?? snapshot.transactions.length) + 1,
                transactions: [
                    ...snapshot.transactions.map((t) =>
                        t.id === txId
                            ? {
                                  ...t,
                                  transferId,
                                  categoryId:
                                      budgetLeg?.accountId === t.accountId
                                          ? budgetLeg.categoryId
                                          : null,
                              }
                            : t,
                    ),
                    paired,
                ].sort(compareTx),
                transfers: [
                    ...snapshot.transfers,
                    {
                        id: transferId,
                        outTxId: Math.sign(original.amount) === 1 ? id : txId,
                        inTxId: Math.sign(original.amount) === 1 ? txId : id,
                        origin: "manual",
                        note: original.comment,
                        outCategoryId:
                            Math.sign(original.amount) === 1 ? null : original.categoryId,
                        inCategoryId: Math.sign(original.amount) === 1 ? original.categoryId : null,
                    },
                ],
            },
        });
        return { transferId, refreshError: null };
    },

    async createTransfer(body) {
        if (isDemo()) {
            const snapshot = requireSnapshot(get().snapshot);
            const nextId = Math.max(0, ...snapshot.transactions.map((t) => t.id)) + 1;
            const transferId = `demo-${nextId}`;
            const currencyOf = (id: Id) =>
                snapshot.accounts.find((a) => a.id === id)?.currency ?? DEFAULT_CURRENCY;
            const base = get().baseCurrency();
            const received =
                body.toAmount ??
                convertAmount(
                    body.amount,
                    currencyOf(body.fromAccountId),
                    currencyOf(body.toAccountId),
                    get().rates(),
                );
            if (received <= 0) {
                throw new Error("received amount must be positive; state the amount that arrived");
            }
            const budgetLeg = transferBudgetCategory(
                snapshot,
                body.fromAccountId,
                body.toAccountId,
                body.categoryId,
            );
            const rows = [
                { accountId: body.fromAccountId, amount: -body.amount },
                {
                    accountId: body.toAccountId,
                    amount: received,
                },
            ].map((r, i) => ({
                id: nextId + i,
                date: body.date,
                amount: r.amount,
                currency: currencyOf(r.accountId),
                baseAmount: convertAmount(r.amount, currencyOf(r.accountId), base, get().rates()),
                accountAmount: r.amount,
                description: "Transfer",
                bankCategory: "",
                mcc: "",
                categoryId: budgetLeg?.accountId === r.accountId ? budgetLeg.categoryId : null,
                accountId: r.accountId,
                transferId,
                comment: body.comment ?? "",
                source: "transfer",
            }));
            const entity = {
                id: transferId,
                outTxId: rows[0]!.id,
                inTxId: rows[1]!.id,
                origin: "manual",
                note: body.comment ?? "",
                createdAt: body.date,
            };
            set({
                snapshot: {
                    ...snapshot,
                    transactions: [...snapshot.transactions, ...rows],
                    transfers: [...snapshot.transfers, entity],
                },
            });
            return transferId;
        }
        const { transferId } = await api.createTransfer(body);
        await get().load();
        return transferId;
    },

    /** Merge two transactions the ledger already holds. Both rows stay exactly
     * as they are — only the link is new — so the next bank sync still
     * recognizes them and cannot bring in a duplicate. */
    async linkTransfer(outTxId, inTxId, accounts) {
        const demo = isDemo();
        const transferId = demo
            ? `demo-link-${outTxId}-${inTxId}`
            : (await api.linkTransfer({ outTxId, inTxId, ...accounts })).transferId;
        // Read after the request so concurrent merges build on the latest ledger.
        const { snapshot, txProgress } = get();
        const out = snapshot?.transactions.find((t) => t.id === outTxId);
        const incoming = snapshot?.transactions.find((t) => t.id === inTxId);
        if (!demo && (accounts || txProgress || !out || !incoming)) {
            await get().load();
            return transferId;
        }
        if (
            !snapshot ||
            !out ||
            !incoming ||
            (accounts?.fromAccountId ?? out.accountId) ===
                (accounts?.toAccountId ?? incoming.accountId)
        )
            throw new Error("Choose two different accounts");
        const source = accounts?.fromAccountId ?? out.accountId;
        const target = accounts?.toAccountId ?? incoming.accountId;
        const sourceTracking = isTracking(snapshot, source);
        const budgetLeg = transferBudgetCategory(
            snapshot,
            source,
            target,
            accounts?.categoryId ?? (sourceTracking ? incoming.categoryId : out.categoryId),
        );
        set({
            snapshot: {
                ...snapshot,
                transactions: snapshot.transactions.map((t) =>
                    t.id === outTxId || t.id === inTxId
                        ? {
                              ...moveToAccount(snapshot, t, t.id === outTxId ? source : target),
                              transferId,
                              categoryId:
                                  budgetLeg?.accountId === (t.id === outTxId ? source : target)
                                      ? budgetLeg.categoryId
                                      : null,
                          }
                        : t,
                ),
                transfers: [
                    ...snapshot.transfers,
                    {
                        id: transferId,
                        outTxId,
                        inTxId,
                        origin: "manual",
                        note: "",
                        outCategoryId: out.categoryId,
                        inCategoryId: incoming.categoryId,
                    },
                ],
            },
        });
        return transferId;
    },

    /** Split a transfer back into two ordinary transactions. Nothing is
     * deleted: to remove the money as well, delete the two rows afterwards. */
    async splitTransfer(transferId) {
        const ids = new Set(Array.isArray(transferId) ? transferId : [transferId]);
        if (!isDemo()) {
            let completed = 0;
            let failure: string | null = null;
            for (const id of ids) {
                try {
                    await api.splitTransfer(id);
                    completed++;
                } catch (error) {
                    failure = `${completed} of ${ids.size} transfers split. ${String(error)}`;
                    break;
                }
            }
            const refreshError = await get().load({ preserveView: true });
            if (refreshError !== null) {
                const result = failure ?? "All selected transfers were split.";
                throw new Error(`${result} Refresh failed: ${refreshError}. Reload the page.`);
            }
            if (failure !== null) throw new Error(failure);
            return;
        }
        const snapshot = requireSnapshot(get().snapshot);
        const selectedIds: ReadonlySet<Transaction["transferId"]> = ids;
        const transfers = new Map<Transaction["transferId"], Snapshot["transfers"][number]>(
            snapshot.transfers.map((t) => [t.id, t]),
        );
        set({
            snapshot: {
                ...snapshot,
                transactions: snapshot.transactions.map((t) => {
                    if (!selectedIds.has(t.transferId)) return t;
                    const transfer = transfers.get(t.transferId);
                    const savedCategory =
                        t.id === transfer?.outTxId
                            ? transfer.outCategoryId
                            : t.id === transfer?.inTxId
                              ? transfer.inCategoryId
                              : undefined;
                    return {
                        ...t,
                        transferId: null,
                        categoryId: savedCategory === undefined ? t.categoryId : savedCategory,
                    };
                }),
                transfers: snapshot.transfers.filter((x) => !ids.has(x.id)),
            },
        });
    },

    /** Split, then delete both rows — the one path that really removes the
     * money. Kept separate from splitTransfer so nothing can destroy a bank's
     * own transactions by accident. */
    async deleteTransferWithLegs(transferId) {
        const transactions = requireSnapshot(get().snapshot).transactions;
        const deleted = isDemo()
            ? transactions.filter((transaction) => transaction.transferId === transferId).length
            : (await api.deleteTransferWithLegs(transferId)).deleted;
        const snapshot = requireSnapshot(get().snapshot);
        set({
            snapshot: {
                ...snapshot,
                transactions: snapshot.transactions.filter((t) => t.transferId !== transferId),
                transfers: snapshot.transfers.filter((x) => x.id !== transferId),
                transactionsTotal: Math.max(
                    0,
                    (snapshot.transactionsTotal ?? snapshot.transactions.length) - deleted,
                ),
            },
        });
        if (get().txProgress) void get().fillTransactions((fillGeneration = {}));
    },

    /** Pairs the server thinks are transfers but is not sure enough to merge
     * unasked. Detection lives on the server so the rule has exactly one
     * implementation; the demo dataset ships its transfers already merged. */
    async transferSuggestions() {
        if (isDemo()) return { rows: [], transactions: [] };
        return api.transferSuggestions();
    },

    async dismissTransferSuggestion(outTxId, inTxId) {
        if (isDemo()) return;
        await api.dismissTransferSuggestion({ outTxId, inTxId });
    },

    async detectTransfers() {
        if (isDemo()) return { merged: [], suggested: 0 };
        const result = await api.detectTransfers();
        if (result.merged.length) await get().load();
        return result;
    },

    async createCategory(body) {
        const stamp = sessionStamp();
        const id = isDemo()
            ? Math.max(0, ...requireSnapshot(get().snapshot).categories.map((c) => c.id)) + 1
            : (await api.createCategory(body)).id;
        assertCurrentSession(stamp);
        const snapshot = requireSnapshot(get().snapshot);
        if (snapshot.categories.some((row) => row.id === id)) return id;
        const categories = [
            ...snapshot.categories,
            {
                id,
                groupId: body.groupId,
                name: body.name,
                keywords: body.keywords ?? "",
                sort: 1e9,
                archived: false,
                ...(body.goalTarget != null
                    ? {
                          goalTarget: body.goalTarget,
                          goalStatus: "active",
                          goalTargetDate: body.goalTargetDate ?? null,
                      }
                    : {}),
            },
        ];
        set({ snapshot: { ...snapshot, categories } });
        return id;
    },

    async patchCategory(id, patch) {
        if (!isDemo()) await api.patchCategory(id, patch);
        const snapshot = requireSnapshot(get().snapshot);
        const targetGroup = snapshot.groups.find((g) => g.id === patch.groupId);
        const movingToNonGoal = targetGroup != null && targetGroup.kind !== "goal";
        const categories = snapshot.categories.map((c) =>
            c.id === id
                ? {
                      ...c,
                      ...(patch.name != null ? { name: patch.name } : {}),
                      ...(patch.groupId != null ? { groupId: patch.groupId } : {}),
                      ...(patch.keywords != null ? { keywords: patch.keywords } : {}),
                      ...(patch.archived != null ? { archived: patch.archived } : {}),
                      ...(patch.goalTarget != null ? { goalTarget: patch.goalTarget } : {}),
                      ...(patch.goalTargetDate != null
                          ? { goalTargetDate: patch.goalTargetDate }
                          : {}),
                      ...(patch.goalStatus != null ? { goalStatus: patch.goalStatus } : {}),
                      ...(movingToNonGoal &&
                      (c.goalTarget != null || c.goalTargetDate != null || c.goalStatus != null)
                          ? { goalTarget: null, goalTargetDate: null, goalStatus: null }
                          : {}),
                  }
                : c,
        );
        set({ snapshot: { ...snapshot, categories } });
    },

    async archiveGoal(id) {
        if (!isDemo()) await api.archiveGoal(id);
        const snapshot = requireSnapshot(get().snapshot);
        const categories = snapshot.categories.map((c) =>
            c.id === id ? { ...c, archived: true, goalStatus: "archived" } : c,
        );
        set({ snapshot: { ...snapshot, categories } });
    },

    async deleteCategory(id) {
        if (!isDemo()) await api.deleteCategory(id);
        else {
            const used = (t: Transaction) => t.transferId != null && t.categoryId === id;
            if (
                requireSnapshot(get().snapshot).transactions.some(used) ||
                get().hiddenTx?.some(used) === true
            ) {
                throw new Error("Category is used by budget transfers; merge it first");
            }
        }
        const snapshot = requireSnapshot(get().snapshot);
        set({
            snapshot: {
                ...snapshot,
                categories: snapshot.categories.filter((c) => c.id !== id),
                budgets: snapshot.budgets.filter((b) => b.categoryId !== id),
                transfers: snapshot.transfers.map((t) => {
                    const transfer = { ...t };
                    if (transfer.outCategoryId === id) transfer.outCategoryId = null;
                    if (transfer.inCategoryId === id) transfer.inCategoryId = null;
                    return transfer;
                }),
                transactions: snapshot.transactions.map((t) =>
                    t.categoryId === id ? { ...t, categoryId: null } : t,
                ),
            },
        });
    },

    async mergeCategory(id, into) {
        if (!isDemo()) await api.mergeCategory(id, into);
        set({ snapshot: mergeCategories(requireSnapshot(get().snapshot), id, into) });
    },

    /** Kanban drop: move a card to `toGroupId` and lay out every category by the
     *  global order in `orderedIds` (assigns 1..N to sort). Optimistic; the group
     *  change and the reorder are both persisted, then resynced on failure. */
    async moveCategory(id, toGroupId, orderedIds, categoryPatch = {}) {
        const snapshot = requireSnapshot(get().snapshot);
        const cat = snapshot.categories.find((c) => c.id === id);
        const groupChanged = cat != null && cat.groupId !== toGroupId;
        const sortById = new Map(orderedIds.map((cid, i) => [cid, i + 1]));
        const categories = snapshot.categories.map((c) => ({
            ...c,
            groupId: c.id === id ? toGroupId : c.groupId,
            ...(c.id === id ? categoryPatch : {}),
            sort: sortById.get(c.id) ?? c.sort,
        }));
        set({ snapshot: { ...snapshot, categories } });
        if (isDemo()) return;
        try {
            const stamp = sessionStamp();
            await chainedBudgetOperation(stamp, async () => {
                const patchBody = cat
                    ? { ...(groupChanged ? { groupId: toGroupId } : {}), ...categoryPatch }
                    : {};
                if (Object.keys(patchBody).length > 0) await api.patchCategory(id, patchBody);
                assertCurrentSession(stamp);
                await api.reorderCategories(orderedIds);
            });
        } catch (e) {
            if (e instanceof SessionChangedError) throw e;
            get().notify({ title: "Failed to move category", theme: "danger", content: String(e) });
            await get().load();
            throw e;
        }
    },

    async createGroup(body) {
        const stamp = sessionStamp();
        const id = isDemo()
            ? Math.max(0, ...requireSnapshot(get().snapshot).groups.map((g) => g.id)) + 1
            : (await api.createGroup(body)).id;
        assertCurrentSession(stamp);
        const snapshot = requireSnapshot(get().snapshot);
        if (snapshot.groups.some((row) => row.id === id)) return id;
        const groups = [...snapshot.groups, { id, name: body.name, kind: body.kind, sort: 1e9 }];
        set({ snapshot: { ...snapshot, groups } });
        return id;
    },

    async patchGroup(id, patch) {
        if (!isDemo()) await api.patchGroup(id, patch);
        const snapshot = requireSnapshot(get().snapshot);
        const groups = snapshot.groups.map((g) => (g.id === id ? { ...g, ...patch } : g));
        set({ snapshot: { ...snapshot, groups } });
    },

    async deleteGroup(id) {
        if (!isDemo()) await api.deleteGroup(id);
        const snapshot = requireSnapshot(get().snapshot);
        set({ snapshot: { ...snapshot, groups: snapshot.groups.filter((g) => g.id !== id) } });
    },

    async reorderGroups(orderedIds) {
        const snapshot = requireSnapshot(get().snapshot);
        const sortById = new Map(orderedIds.map((gid, i) => [gid, i + 1]));
        const groups = snapshot.groups.map((g) => {
            const sort = sortById.get(g.id) ?? g.sort;
            return { ...g, ...(sort === undefined ? {} : { sort }) };
        });
        set({ snapshot: { ...snapshot, groups } });
        if (isDemo()) return;
        await chainedBudgetOperation(sessionStamp(), () => api.reorderGroups(orderedIds)).catch(
            async (e) => {
                if (e instanceof SessionChangedError) return;
                get().notify({
                    title: "Failed to reorder groups",
                    theme: "danger",
                    content: String(e),
                });
                await get().load();
            },
        );
    },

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
    warming = undefined;
    fillGeneration = {};
    loadGeneration = {};
    snapshotReplacementEpoch = {};
    hiddenEpoch = {};
    txPatchChain.clear();
    txMutationEpoch = {};
    nextTxFieldRevision = 0;
    txFieldRevisions = new Map();
    budgetOperationTail = Promise.resolve();
    sessionEpoch = {};
    nextBudgetRevision = 0;
    budgetRevisions.clear();
    failedBudgetWrites.clear();
    budgetBaselines = new Map();
    hiddenRevisions = new Map();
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

function hasAccountHistory(snapshot: Snapshot, hidden: Transaction[] | null, id: Id) {
    const belongs = (t: Transaction) => t.accountId === id;
    return snapshot.transactions.some(belongs) || hidden?.some(belongs) === true;
}

function isTracking(snapshot: Snapshot, id: Id) {
    return snapshot.accounts.some((account) => account.id === id && account.offBudget === true);
}

function transferBudgetCategory(
    snapshot: Snapshot,
    from: Id,
    to: Id,
    categoryId: Id | null | undefined,
) {
    const fromTracking = isTracking(snapshot, from);
    const toTracking = isTracking(snapshot, to);
    if (fromTracking === toTracking) return null;
    const category = snapshot.categories.find((c) => c.id === categoryId);
    const kind = snapshot.groups.find((g) => g.id === category?.groupId)?.kind;
    if (!category || (fromTracking ? kind !== "income" : kind !== "expense" && kind !== "goal")) {
        throw new Error(
            "Select a matching category on the budget side before linking this transfer",
        );
    }
    return { accountId: fromTracking ? to : from, categoryId: category.id };
}

function transactionCurrency(snapshot: Snapshot, transaction: Transaction) {
    return normalizeCurrency(
        transaction.currency ??
            snapshot.accounts.find((a) => a.id === transaction.accountId)?.currency,
    );
}

function moveToAccount(
    snapshot: Snapshot,
    transaction: Transaction,
    accountId: Id,
    newCurrency?: string,
) {
    if (accountId === transaction.accountId && newCurrency === undefined) return transaction;
    const currency = transactionCurrency(snapshot, transaction);
    const target =
        newCurrency ??
        snapshot.accounts.find((a) => a.id === accountId)?.currency ??
        DEFAULT_CURRENCY;
    return {
        ...transaction,
        accountId,
        currency,
        accountAmount: convertAmount(transaction.amount, currency, target, snapshot.rates ?? []),
    };
}

function refundTargets(snapshot: Snapshot, refund: Transaction): Record<string, (string | null)[]> {
    type Target = [Id, string | null, number];
    const purchases: Target[] = [],
        linked: Target[] = [];
    if (refund.transferId != null || (refund.splits?.length ?? 0) > 0) return {};
    const currencies = new Map(snapshot.accounts.map((a) => [a.id, a.currency]));
    for (const t of snapshot.transactions) {
        if (t.id === refund.id) continue;
        if (t.refundOfId != null) linked.push([t.refundOfId, t.refundPartId ?? null, t.amount]);
        if (
            t.transferId != null ||
            t.date > refund.date ||
            normalizeCurrency(t.currency ?? currencies.get(t.accountId)) !==
                normalizeCurrency(refund.currency ?? currencies.get(refund.accountId)) ||
            isTracking(snapshot, t.accountId) !== isTracking(snapshot, refund.accountId)
        )
            continue;
        if (t.splits && Boolean(t.splits.length)) {
            for (const p of t.splits) purchases.push([t.id, p.uid ?? String(p.id), p.amount]);
        } else purchases.push([t.id, null, t.amount]);
    }
    return utility(z.record(z.string(), z.array(z.string().nullable())), {
        eligible: { credit: refund.amount, purchases, linked },
    });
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
    warming = undefined;
    snapshotReplacementEpoch = {};
    fillGeneration = {};
    const reloadHidden = state.hiddenTx !== null || hiddenRequest === hiddenEpoch;
    useStore.setState({
        snapshot,
        error: null,
        hiddenTx: null,
        cursor: cursors.get(snapshot) ?? state.cursor,
    });
    if (reloadHidden) void state.loadHiddenTx();
    return true;
}
