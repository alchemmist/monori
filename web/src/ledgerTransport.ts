import { readToken, apiFetch, json } from "./apiTransport.js";
import { ensureKernelReady } from "./engine/kernel.js";
import { retainPage } from "./engine/reportWorker.js";
import { reconstruct } from "./ledgerDelta.js";
import { packets, registerSeed, ledgerRows, revisions } from "./engine/ledger.js";
import { pageCache } from "./ledgerCache.js";
import { LedgerPage } from "../mfk/mfk_wasm.js";
import { readBudgetTable } from "./engine/budget.js";
import { cursors } from "./live.js";
import type { Snapshot, Transaction, TransactionPage } from "./types.js";
import { z } from "zod";
import { snapshotSchema, transactionPageSchema } from "./apiSchemas.js";

export const snapshotMedia = "application/vnd.monori.snapshot";

const metadataSchema = snapshotSchema.omit({ transactions: true });

export async function readSnapshot(response: Response): Promise<Snapshot> {
    if (!response.ok || response.headers.get("Content-Type") !== snapshotMedia)
        return json(snapshotSchema)(response);
    const buffer = await response.arrayBuffer();
    const frame = new DataView(buffer);
    if (frame.getUint32(0) !== 0x4d464b53) throw new Error("Invalid snapshot");
    const size = frame.getUint32(4, true);
    const metadata = metadataSchema.parse(
        JSON.parse(
            new TextDecoder("utf-8", { fatal: true }).decode(new Uint8Array(buffer, 8, size)),
        ),
    );
    await ensureKernelReady();
    const page = new LedgerPage(new Uint8Array(buffer, 8 + size));
    if (metadata.transactionsTotal !== page.total() || page.count() > page.total())
        throw new Error("Inconsistent transaction count");
    const transactions = ledgerRows.parse(page.window(0, page.count())).reverse();
    retainPage(page, new Uint8Array(buffer, 8 + size));
    registerSeed(transactions, page);
    const seed = { ...metadata, transactions };
    const revision = response.headers.get("X-Monori-Ledger");
    if (revision !== null) revisions.set(seed, revision);
    return seed;
}

const ledgerMedia = "application/vnd.monori.ledger";

export async function readLedgerPage(
    url: string,
    retry = false,
    snapshot?: Snapshot,
    next?: string,
): Promise<TransactionPage> {
    const token = readToken();
    const expected = snapshot && revisions.get(snapshot);
    const cache = retry ? undefined : await pageCache(url, token, expected, snapshot, next);
    if (cache?.verified !== undefined) return decodePage(cache.data, cache.verified);
    const headers: Record<string, string> = { Accept: ledgerMedia };
    if (cache?.etag != null) headers["If-None-Match"] = cache.etag;
    if (cache?.data && typeof Worker !== "undefined") headers["X-Monori-Delta"] = "1";
    const response = await apiFetch(url, { headers }, token);
    async function applyDelta(base: ArrayBuffer) {
        try {
            return await reconstruct({
                base,
                delta: await response.arrayBuffer(),
                target: response.headers.get("X-Monori-Target"),
            });
        } catch (error) {
            if (readToken() !== token) throw error;
            return null;
        }
    }

    const cached = response.status === 304 ? cache?.data : undefined;
    async function decodeResponse() {
        let bytes: ArrayBuffer;
        if (
            response.ok &&
            response.headers.get("Content-Type") === "application/vnd.monori.delta" &&
            cache?.data
        ) {
            const delta = await applyDelta(cache.data);
            if (!delta) return null;
            bytes = delta;
        } else {
            if (!cached && (!response.ok || response.headers.get("Content-Type") !== ledgerMedia))
                return { fallback: json(transactionPageSchema, token)(response) };
            bytes = cached ?? (await response.arrayBuffer());
        }
        return bytes;
    }
    const bytes = await decodeResponse();
    if (bytes === null) return readLedgerPage(url, true);
    if ("fallback" in bytes) return bytes.fallback;
    const revision = response.headers.get("X-Monori-Ledger");
    const page = await decodePage(bytes, revision);
    const persistPage = () => {
        if (
            cache &&
            (!cached ||
                (expected !== undefined &&
                    revision === expected &&
                    localStorage.getItem("monori_ledger_storage") === "sqlite"))
        )
            void cache.save(bytes, revision).catch(() => undefined);
    };

    persistPage();
    return page;
}

async function decodePage(bytes: ArrayBuffer, revision: string | null): Promise<TransactionPage> {
    await ensureKernelReady();
    const page = new LedgerPage(new Uint8Array(bytes));
    const rowCount = page.count();
    let rows: Transaction[] | undefined;
    const result: TransactionPage = {
        total: page.total(),
        rowCount,
        get rows() {
            if (!rows) {
                rows = ledgerRows.parse(page.window(0, rowCount));
            }
            return rows;
        },
    };
    retainPage(page, new Uint8Array(bytes));
    if (revision !== null) revisions.set(result, revision);
    packets.set(result, page);
    return result;
}

const viewSchema = snapshotSchema.omit({ transactions: true, transfers: true }).extend({
    start: z.number().int(),
    first: z.number().int(),
    last: z.number().int(),
    counts: z.record(z.string(), z.number().int().positive()),
    year: z.number().int().optional(),
});

export async function readView(response: Response, floor: number, year: number): Promise<Snapshot> {
    if (!response.ok) return json(z.never())(response);
    const buffer = await response.arrayBuffer();
    const { frame, header, size, bootstrap, tableSize, packetSize } = viewHeader(buffer);
    const text = new TextDecoder("utf-8", { fatal: true }).decode(
        new Uint8Array(buffer, header, size),
    );
    const data: unknown = JSON.parse(text);
    const { start, first, last, counts, year: tableYear, ...metadata } = viewSchema.parse(data);
    let initial;
    if (bootstrap) {
        if (tableYear !== year || start > year) throw new Error("Invalid budget view year");
        const table = new BigInt64Array(tableSize / 8);
        for (let i = 0; i < table.length; i++)
            table[i] = frame.getBigInt64(header + size + i * 8, true);
        initial = { year, results: readBudgetTable(table, Math.max(start, year - 1), year) };
    }
    const original: Snapshot = { ...metadata, transactions: [], transfers: [] };
    const packet = new Uint8Array(buffer, header + size + tableSize, packetSize);
    const snapshot: Snapshot = {
        ...original,
        budgetView: {
            original,
            start,
            first,
            last,
            counts,
            packet,
            floor,
            ...(initial && { initial }),
        },
    };
    const cursor = response.headers.get("X-Monori-Cursor");
    if (cursor != null) cursors.set(snapshot, cursor);
    return snapshot;
}

function viewHeader(buffer: ArrayBuffer) {
    const frame = new DataView(buffer);
    const version = frame.getUint32(0);
    if (version !== 0x4d425631 && version !== 0x4d425632) throw new Error("Invalid budget view");
    const bootstrap = version === 0x4d425632;
    const header = bootstrap ? 16 : 8;
    const size = frame.getUint32(4, true);
    const tableSize = bootstrap ? frame.getUint32(8, true) : 0;
    const packetSize = bootstrap ? frame.getUint32(12, true) : buffer.byteLength - header - size;
    if (
        packetSize === 0 ||
        tableSize % 8 !== 0 ||
        header + size + tableSize + packetSize !== buffer.byteLength
    )
        throw new Error("Invalid budget view");

    return { frame, header, size, bootstrap, tableSize, packetSize };
}
