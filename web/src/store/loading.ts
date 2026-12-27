import type { Snapshot } from "../types.js";
import {
    type Pages,
    firstRows,
    fillGeneration,
    restartPaging,
    invalidateWarmedLedger,
    warming,
    prefetchLedger,
} from "./paging.js";
import { cursors } from "../live.js";
import { ensureKernelReady } from "../engine/kernel.js";
import type { StoreApi } from "zustand";
import type { StoreState } from "../store.js";
import type { ActionContext } from "./context.js";
import { SessionChangedError } from "./context.js";
import { hasPendingHiddenRead } from "./visibility.js";
import { epochs } from "./epochs.js";
import { api } from "../api.js";
export interface LoadingActions {
    load: (options?: {
        preserveView?: boolean;
        budgetFloor?: number;
        ledgerEntry?: boolean;
        prefetch?: boolean;
        retryRevision?: boolean;
    }) => Promise<string | null>;
}

let loadGeneration: { pendingSnapshot?: boolean } = {};

export function invalidateLoad() {
    loadGeneration = {};
}
export function createLoadingActions({
    get,
    set,
    isDemo,
    pendingWrites,
}: Pick<ActionContext, "get" | "set" | "isDemo"> & {
    pendingWrites: () => Promise<void>;
}): LoadingActions {
    return {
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
                if (!sameSession())
                    throw new SessionChangedError("Session changed. Reload the page.");
            };
            function matchingWarmup() {
                return budgetFloor == null &&
                    warming?.owner === previous &&
                    warming.token === ownerToken
                    ? warming
                    : undefined;
            }
            const warm = matchingWarmup();
            invalidateWarmedLedger();
            let pages: Pages | undefined;
            const mutationEpoch = epochs.txMutation;
            const generation = preserveView ? fillGeneration : restartPaging();
            // Do not briefly render a prior account's hidden ledger while the new
            // snapshot is loading. The epoch also discards any old hidden request.
            function resetHidden() {
                const reloadHidden = get().hiddenTx !== null;
                if (!preserveView) {
                    epochs.hidden = {};
                    set({ hiddenTx: null, sqlFilter: null });
                }
                return reloadHidden;
            }
            const reloadHidden = resetHidden();
            function failLoad(e: unknown) {
                const error = String(e);
                if (request === loadGeneration) invalidateWarmedLedger();
                if (request === loadGeneration && generation === fillGeneration && !preserveView)
                    set({ error, loading: false, txProgress: null, kernelPending: false });
                return error;
            }

            async function openDemo() {
                const [{ createDemoView }] = await Promise.all([
                    import("../demo/demoData.js"),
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

            try {
                if (isDemo()) return await openDemo();
                async function readLedger() {
                    if (get().snapshot?.budgetView) await pendingWrites();
                    const kernel = ensureKernelReady();
                    void kernel.catch(() => {});
                    const cached = warm && (await warm.first);

                    async function requestSnapshot() {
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

                        return snapshot;
                    }

                    const snapshot = await requestSnapshot();
                    if (typeof snapshot === "string") return snapshot;
                    return { snapshot, kernel };
                }
                const loaded = await readLedger();
                if (typeof loaded === "string") return loaded;
                const { snapshot, kernel } = loaded;
                async function initializeLedger(snapshot: Snapshot) {
                    const bootstrap = snapshot.budgetView?.initial != null;
                    if (!bootstrap) await kernel;
                    function outdated() {
                        return (
                            request !== loadGeneration ||
                            generation !== fillGeneration ||
                            (preserveView && mutationEpoch !== epochs.txMutation)
                        );
                    }

                    if (outdated()) return "Transaction list changed during refresh. Please retry.";
                    function publishInitial(snapshot: Snapshot, bootstrap: boolean) {
                        checkSession();
                        epochs.snapshotReplacement = {};
                        const loaded = snapshot.transactions.length;
                        const total = snapshot.transactionsTotal ?? loaded;
                        // Commit the first rows before paging, even on a cold lazy route.
                        const start = () => {
                            if (generation === fillGeneration && sameSession())
                                void get().fillTransactions(
                                    restartPaging(),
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

                        return staged;
                    }

                    const staged = publishInitial(snapshot, bootstrap);
                    if (bootstrap) {
                        async function finishBootstrap() {
                            try {
                                await kernel;
                            } catch (e) {
                                const error = String(e);
                                if (request === loadGeneration && sameSession())
                                    set({
                                        error,
                                        loading: false,
                                        txProgress: null,
                                        kernelPending: false,
                                    });
                                return error;
                            }
                            if (request !== loadGeneration || !sameSession())
                                return "Transaction list changed during refresh. Please retry.";
                            set({ kernelPending: false });

                            return null;
                        }

                        const problem = await finishBootstrap();
                        if (problem !== null) return problem;
                    }
                    return staged;
                }
                const result = await initializeLedger(snapshot);
                if (typeof result === "string") return result;
                const staged = result;
                if (snapshot.budgetView) {
                    function warmPages(snapshot: Snapshot) {
                        // Give the budget request exclusive priority over speculative ledger reads.
                        if (
                            prefetch &&
                            request === loadGeneration &&
                            get().snapshot === snapshot &&
                            sameSession()
                        )
                            prefetchLedger(snapshot, ownerToken);
                    }

                    warmPages(snapshot);
                    return null;
                }
                invalidateWarmedLedger();
                if (reloadHidden) void get().loadHiddenTx();
                if (staged) return null;
            } catch (e) {
                return failLoad(e);
            } finally {
                request.pendingSnapshot = false;
            }
            const fill = get().fillTransactions(restartPaging(), pages, true, retryRevision);
            // A revision retry is part of the original fill, including any edit awaiting it.
            if (!retryRevision) await fill;
            return null;
        },
    };
}
export async function refreshSnapshot(useStore: StoreApi<StoreState>, current: () => boolean) {
    const before = useStore.getState();
    if (!ready(before) || !before.snapshot) return false;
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

function ready(state: StoreState) {
    return !(
        loadGeneration.pendingSnapshot === true ||
        !state.snapshot ||
        state.txProgress ||
        state.loading
    );
}
