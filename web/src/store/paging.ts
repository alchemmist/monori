import { localTables, saveTable, restoreTable } from "../engine/localTable.js";
import { addReportPage } from "../engine/reportWorker.js";
import {
    LedgerFill,
    nativeSnapshot,
    packets,
    takeSeed,
    peekSeed,
    revisions,
} from "../engine/ledger.js";
import { compareTx, mergeTransactions } from "../mergeTransactions.js";
import type { ActionContext } from "./context.js";
import { api } from "../api.js";
import type { TransactionPage, Transaction, Snapshot, Id } from "../types.js";
export interface PagingActions {
    fillTransactions: (
        generation?: object,
        pages?: Pages,
        native?: boolean | "staged",
        retryRevision?: boolean,
    ) => Promise<void>;
}
/** Rows per background chunk once the light snapshot has painted. */
export const TX_CHUNK = 5000;

/** How long chunks are allowed to pile up before they land in the snapshot.
 * Every snapshot write re-runs the budget/dashboard math over the whole ledger,
 * so on a fast link the chunks are coalesced instead of recomputing per chunk. */
export const TX_FLUSH_MS = 250;

export let fillGeneration = {};
export function restartPaging() {
    fillGeneration = {};
    return fillGeneration;
}
export function prefetchLedger(snapshot: Snapshot, ownerToken: string | null) {
    warming = warmLedger(snapshot, ownerToken);
}
export type Pages = Map<number, Promise<TransactionPage | null>>;
export const firstRows = { light: true, limit: 100 };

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
export let warming: ReturnType<typeof warmLedger> | undefined;

// A server-side write can leave the budget snapshot (the prefetch owner) unchanged.
export function invalidateWarmedLedger() {
    warming = undefined;
}

const now = () => (typeof performance !== "undefined" ? performance.now() : 0);

export function createPagingActions({
    get,
    set,
    requireSnapshot,
}: Pick<ActionContext, "get" | "set" | "requireSnapshot">): PagingActions {
    return {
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
            const source = get().snapshot;
            if (!source) return;
            const snapshot = source;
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
            function canRestore(snapshot: Snapshot) {
                return (
                    snapshot.transactions.length === firstRows.limit &&
                    peekSeed(snapshot.transactions) !== undefined &&
                    localStorage.getItem("monori_ledger_storage") === "sqlite"
                );
            }
            function localIdentity() {
                return ownerToken != null &&
                    ownerToken !== "" &&
                    revision !== undefined &&
                    canRestore(snapshot)
                    ? { ownerToken, revision }
                    : null;
            }
            const identity = localIdentity();
            const local = identity !== null;
            async function restoreIndex() {
                if (!local) return false;
                const { ownerToken, revision } = identity;
                const index = await restoreTable(
                    ownerToken,
                    revision,
                    snapshot,
                    TX_CHUNK,
                    async () => {
                        if (generation !== fillGeneration || get().snapshot !== snapshot) return;
                        await get().fillTransactions(generation, pages, true, retryRevision);
                    },
                ).catch(() => undefined);
                if (
                    generation !== fillGeneration ||
                    ownerToken !== localStorage.getItem("monori_token")
                )
                    return true;
                if (index && get().snapshot === snapshot) {
                    localTables.set(snapshot, index);
                    set({ txProgress: null });
                    return true;
                }
                return false;
            }

            function shouldRestore() {
                return (
                    local &&
                    native === "staged" &&
                    !location.search &&
                    !get().tabs.length &&
                    !get().hiddenTx
                );
            }
            if (shouldRestore() && (await restoreIndex())) return;
            let published = snapshot;
            const directSeed =
                native !== false
                    ? takeSeed(snapshot.transactions, localTables.has(snapshot))
                    : undefined;
            const direct = directSeed;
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
            function appendPage(page: TransactionPage) {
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
                return done;
            }

            async function appendNative(
                page: TransactionPage,
                direct: NonNullable<typeof directSeed>,
            ) {
                const packet = packets.get(page);
                if (!packet || get().snapshot !== published || page.total !== total) {
                    await get().fillTransactions(generation);
                    return false;
                }
                const count = packet.count();
                if (count !== Math.min(TX_CHUNK, total - offset))
                    throw new Error("Ledger changed during refresh");
                packets.delete(page);
                addReportPage(direct, packet);
                direct.append(packet);
                offset += count;
                if (offset === total) {
                    if (local)
                        void saveTable(identity.ownerToken, identity.revision, direct, total).catch(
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
                return true;
            }

            async function retryLoad() {
                if (!retryRevision) throw new Error("Ledger changed during refresh");
                const error = await get().load({
                    preserveView: true,
                    ledgerEntry: native === "staged",
                    retryRevision: false,
                });
                if (error !== null) throw new Error(error);
                return;
            }

            async function nextPage(snapshot: Snapshot) {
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

                return page;
            }

            try {
                async function fillPages() {
                    for (;;) {
                        const page = await nextPage(snapshot);
                        if (!page) return;
                        if (
                            direct &&
                            get().snapshot === published &&
                            revisions.get(snapshot) !== revisions.get(page)
                        ) {
                            return await retryLoad();
                        }
                        if (direct) {
                            const again = await appendNative(page, direct);
                            if (again !== true) return;
                            continue;
                        }
                        if (appendPage(page)) return;
                    }
                }
                await fillPages();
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
    };
}
