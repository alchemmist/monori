import { PendingReport } from "./reportWorker.js";
import { z } from "zod";
import { LedgerPage, type Ledger } from "../../mfk/mfk_wasm.js";
import { localWindow } from "../ledgerCache.js";
import type { Snapshot, Transaction } from "../types.js";
import { ledgerRows } from "./ledger.js";

// Only the default newest-first table is reusable. A different query, an edit
// or a report resumes the normal fill; this is never a financial snapshot.
const address = "transactions/default-v1";
const metadata = z.object({
    total: z.number(),
    summary: z.unknown(),
    facets: z.unknown(),
    bounds: z.array(z.string()),
});
export const localTables = new WeakMap<Snapshot, LocalTable>();
export async function saveTable(token: string, revision: string, ledger: Ledger, total: number) {
    const table = ledger.table({
        filter: {},
        range: [null, null],
        transfers: false,
        expanded: [],
        sort: null,
    });
    const summary: unknown = table.summary();
    const keys = table.keys();
    const positions = ledger.positions(keys);
    const facets: unknown = ledger.facets();
    const header = new TextEncoder().encode(
        JSON.stringify({ total, summary, facets, bounds: ledger.bounds() }),
    );
    const start = Math.ceil((header.length + 4) / 8) * 8;
    const bytes = new Uint8Array(start + keys.byteLength + positions.byteLength);
    new DataView(bytes.buffer).setUint32(0, header.length, true);
    bytes.set(header, 4);
    bytes.set(new Uint8Array(keys.buffer, keys.byteOffset, keys.byteLength), start);
    bytes.set(
        new Uint8Array(positions.buffer, positions.byteOffset, positions.byteLength),
        start + keys.byteLength,
    );
    await localWindow(token, revision, address, "table", bytes);
}

export async function restoreTable(
    token: string,
    revision: string,
    snapshot: Snapshot,
    chunk: number,
    hydrate: () => Promise<void>,
) {
    const bytes = await localWindow(token, revision, address, "table");
    if (!bytes) return;
    const size = new DataView(bytes).getUint32(0, true);
    const header = metadata.parse(
        JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, 4, size))),
    );
    if (header.total !== snapshot.transactionsTotal) return;
    const start = Math.ceil((size + 4) / 8) * 8;
    const count = (bytes.byteLength - start) / 20;
    const keys = new BigInt64Array(bytes, start, count * 2);
    const positions = new Uint32Array(bytes, start + count * 16, count);
    return new LocalTable(
        header,
        keys,
        positions,
        token,
        revision,
        snapshot.transactions,
        chunk,
        hydrate,
    );
}

export class LocalTable {
    private readonly first = new Map<number, Transaction>();
    private rows = new Map<number, Transaction>();
    private full: PendingReport | undefined;
    private unavailable: PendingReport | undefined;
    get failed() {
        return this.unavailable !== undefined;
    }
    waitForRecovery() {
        if (this.unavailable) throw this.unavailable;
    }
    dismissFailure() {
        this.unavailable?.finish();
        this.unavailable = undefined;
    }
    fail() {
        this.unavailable ??= new PendingReport();
        this.full = undefined;
    }
    private pending: PendingReport | undefined;
    constructor(
        readonly header: z.infer<typeof metadata>,
        readonly keys: BigInt64Array,
        private readonly positions: Uint32Array,
        private readonly token: string,
        private readonly revision: string,
        seed: Transaction[],
        private readonly chunk: number,
        private readonly hydrate: () => Promise<void>,
    ) {
        for (const row of seed) this.first.set(row.id, row);
    }
    resume() {
        if (!this.full) {
            this.dismissFailure();
            const pending = (this.full = new PendingReport());
            void Promise.resolve().then(this.hydrate).finally(pending.finish);
        }
        return this.full;
    }
    window(start: number, end: number) {
        const pages = new Map<number, number[]>();
        const visible = new Map<number, Transaction>();
        for (let i = start; i < Math.min(end, this.positions.length); i++) {
            const id = Number(this.keys[2 * i]);
            const row = this.first.get(id) ?? this.rows.get(id);
            if (row) {
                visible.set(id, row);
                continue;
            }
            const offset =
                this.first.size +
                Math.floor((this.positions[i]! - this.first.size) / this.chunk) * this.chunk;
            const group = pages.get(offset) ?? [];
            group.push(id);
            pages.set(offset, group);
        }
        if (!pages.size) return visible;
        // Retry through the route Suspense boundary. Retain at most the last
        // visible window in addition to the fresh server seed.
        if (!this.pending) {
            const pending = (this.pending = new PendingReport());
            void this.read(pages, visible)
                .catch(() => this.resume())
                .finally(() => {
                    this.pending = undefined;
                    pending.finish();
                });
        }
        throw this.pending;
    }
    private async read(pages: Map<number, number[]>, visible: Map<number, Transaction>) {
        for (const [offset, ids] of pages) {
            const url = `/api/transactions?limit=${this.chunk}&offset=${offset}`;
            const bytes = await localWindow(this.token, this.revision, url, ids);
            if (!bytes) throw new Error("Ledger window unavailable");
            const packet = LedgerPage.from_records(new Uint8Array(bytes), ids.length);
            try {
                for (const row of ledgerRows.parse(packet.window(0, ids.length)))
                    visible.set(row.id, row);
            } finally {
                packet.free();
            }
        }
        this.rows = visible;
    }
}
