import type { Ledger, LedgerPage } from "../../mfk/mfk_wasm.js";

interface Open {
    pages: Uint8Array[];
    grid: string;
    book: string;
    action: string;
    balances: string;
}
export type ReportRequest = Open | { id: number; action: string };
type Ready = { table: BigInt64Array; balances: string };
type Reply = Ready | { id: number; result: string } | null;
const inputs = new WeakMap<Ledger, Uint8Array[]>();
const packets = new WeakMap<LedgerPage, Uint8Array>();
export function retainPage(page: LedgerPage, data: Uint8Array) {
    if (typeof Worker !== "undefined") packets.set(page, data);
}
export function addReportPage(ledger: Ledger, page: LedgerPage, first = false) {
    const bytes = packets.get(page);
    if (!bytes) {
        inputs.delete(ledger);
        return;
    }
    if (first) inputs.set(ledger, []);
    inputs.get(ledger)?.push(bytes);
    packets.delete(page);
}

// A pending read is a thenable for the route Suspense boundary. Cancellation
// also wakes readers so a terminated worker cannot leave the page blocked.
export class PendingReport extends Error implements PromiseLike<void> {
    finish!: () => void;
    private readonly done = new Promise<void>((resolve) => {
        this.finish = resolve;
    });
    readonly then = this.done.then.bind(this.done);
}

// A single authenticated generation owns the worker. Suspense retries reads
// against the same action, including after a scoped report is remounted.
function start(worker: Worker, request: Open) {
    let next = 0;
    let ready: Ready | undefined;
    let stopped = false;
    const opened = new PendingReport();
    const pending = new Map<number, { action: string; finish: () => void }>();
    const cache = new Map<string, string | PendingReport>();
    function stop() {
        stopped = true;
        worker.terminate();
        opened.finish();
        for (const entry of pending.values()) entry.finish();
        pending.clear();
        cache.clear();
    }
    worker.onerror = stop;
    worker.onmessageerror = stop;
    worker.onmessage = (event: MessageEvent<Reply>) => {
        const reply = event.data;
        if (stopped) return;
        if (!reply) {
            stop();
            return;
        }
        if ("table" in reply) {
            ready = reply;
            opened.finish();
            return;
        }
        const entry = pending.get(reply.id);
        if (entry) {
            pending.delete(reply.id);
            cache.set(entry.action, reply.result);
            entry.finish();
        }
    };
    worker.postMessage(
        request,
        request.pages.map((bytes) => bytes.buffer),
    );
    function read() {
        if (stopped) return;
        if (!ready) throw opened;
        return ready;
    }
    function execute(action: string) {
        if (!read()) return;
        const value = cache.get(action);
        if (typeof value === "string") return value;
        if (value) throw value;
        const id = ++next;
        const promise = new PendingReport();
        pending.set(id, { action, finish: promise.finish });
        cache.set(action, promise);
        worker.postMessage({ id, action });
        throw promise;
    }
    return { read, execute, stop };
}
let active: { ledger: Ledger; action: string; client: ReturnType<typeof start> } | undefined;
export function stopReports() {
    active?.client.stop();
    active = undefined;
}
export function reports(ledger: Ledger | undefined) {
    return active?.ledger === ledger ? active?.client : undefined;
}
export function reportTable(ledger: Ledger, request: Omit<Open, "pages">) {
    const pages = inputs.get(ledger);
    if (pages) {
        inputs.delete(ledger);
        stopReports();
        let worker: Worker | undefined;
        try {
            worker = new Worker(new URL("../report.worker.ts", import.meta.url), {
                type: "module",
            });
            active = {
                ledger,
                action: request.action,
                client: start(worker, { ...request, pages }),
            };
        } catch {
            worker?.terminate();
        }
    }
    if (active?.action === request.action) return reports(ledger)?.read()?.table;
}
