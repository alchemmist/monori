import { afterEach, expect, it, vi } from "vitest";
import { Ledger, LedgerPage } from "../../mfk/mfk_wasm.js";
import {
    addReportPage,
    PendingReport,
    retainPage,
    reports,
    reportBasis,
    stopReports,
} from "./reportWorker.js";
import { nativeSnapshot, ledgerRows, withBudgets, registerSeed, takeSeed } from "./ledger.js";
import { balances, project, budgetTable, dashboard, economicReport } from "./kernel.js";
import { buildSnapshot } from "../test/render.js";

function packetBytes(total = 1, id = 3) {
    const bytes = Uint8Array.from(
        atob("TUZLTAEDAQYKMjAyNi0wMy0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAQQCAAAAAAAAAAAA"),
        (c) => c.charCodeAt(0),
    );
    bytes[5] = total;
    bytes[7] = 2 * id;
    return bytes;
}
function fixture() {
    const bytes = packetBytes();
    const packet = new LedgerPage(bytes);
    const ledger = new Ledger([]);
    const reference = buildSnapshot({ transactions: ledgerRows.parse(packet.window(0, 1)) });
    retainPage(packet, bytes);
    addReportPage(ledger, packet, true);
    ledger.append(packet);
    const state = nativeSnapshot(buildSnapshot(), ledger, 1);
    return { reference, state, ledger };
}
function suspend(read: () => unknown) {
    try {
        read();
    } catch (e) {
        if (e instanceof PendingReport) return e;
        throw e;
    }
    throw new Error("Expected pending worker action");
}
afterEach(() => {
    stopReports();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});
it("runs a financial session in a worker and services each distinct action once", async () => {
    const scope: {
        location: Location;
        onmessage: (event: MessageEvent) => void;
        postMessage: (data: unknown) => void;
    } = { location, onmessage: vi.fn(), postMessage: vi.fn() };
    vi.stubGlobal("self", scope);
    await import("../report.worker.js");
    const fail = vi.fn();
    scope.postMessage = fail;
    scope.onmessage(new MessageEvent("message", { data: { id: 99, action: "invalid" } }));
    await vi.waitFor(() => expect(fail).toHaveBeenCalledWith(null));
    const sent = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            onmessage: (event: MessageEvent) => void = vi.fn();
            terminate = vi.fn();
            postMessage(data: unknown) {
                sent();
                scope.postMessage = (result) =>
                    this.onmessage(new MessageEvent("message", { data: result }));
                scope.onmessage(new MessageEvent("message", { data }));
            }
        },
    );
    const { reference, state, ledger } = fixture();
    const local = vi.spyOn(ledger, "session");
    const reconcile = vi.spyOn(ledger, "balances");
    const grid = () => budgetTable(state, "2026-01", "2026-03");
    await suspend(grid);
    expect(grid()).toEqual(budgetTable(reference, "2026-01", "2026-03"));
    expect(balances(state)).toEqual({ 1: { accepted: "99877", delta: null } });
    expect(reconcile).not.toHaveBeenCalled();
    expect(balances(state, { 1: 100000 })).toEqual({ 1: { accepted: "99877", delta: "123" } });
    const now = new Date(2026, 2, 1);
    const kpis = () => dashboard(state, now, [], []);
    const pending = suspend(kpis);
    expect(suspend(kpis)).toBe(pending);
    await pending;
    expect(kpis()).toEqual(dashboard(reference, now, [], []));
    await suspend(() => project(state));
    expect(project(state)).toEqual(project(reference));
    await suspend(() => economicReport(state));
    expect(economicReport(state)).toEqual(economicReport(reference));
    const budgets = [{ categoryId: 2, year: 2026, month: 3, amount: 12345 }];
    const materialize = vi.spyOn(ledger, "window");
    expect(budgetTable(withBudgets(state, budgets), "2026-01", "2026-03")).toEqual(
        budgetTable({ ...reference, budgets }, "2026-01", "2026-03"),
    );
    expect(local).not.toHaveBeenCalled();
    expect(materialize).not.toHaveBeenCalled();
    expect(balances({ accounts: [{ id: 1 }], transactions: state.transactions })).toEqual({
        1: { accepted: "-123", delta: null },
    });
    expect(reconcile).toHaveBeenCalledTimes(2);
    expect(project(state, { floor: "2026-03" }).analytics.totals.expense).toBe("123");
    expect(local).toHaveBeenCalledOnce();
    expect(sent).toHaveBeenCalledTimes(4);
    expect(reports(ledger)).toBeDefined();
    const another = suspend(() => reports(ledger)!.execute("cancel"));
    stopReports();
    await another;
});
it("wakes blocked reads on disposal and ignores late replies", async () => {
    const terminate = vi.fn();
    let reply: (event: MessageEvent) => void = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            onmessage = vi.fn();
            terminate = terminate;
            postMessage() {
                reply = this.onmessage;
            }
        },
    );
    const { state, ledger } = fixture();
    const client = () => reports(ledger);
    const pending = suspend(() => budgetTable(state, "2026-01", "2026-03"));
    const first = client()!;
    stopReports();
    await pending;
    reply(new MessageEvent("message", { data: null }));
    expect(first.execute("old")).toBeUndefined();
    expect(terminate).toHaveBeenCalledOnce();
    expect(client()).toBeUndefined();
});
it("reuses the local kernel if a worker fails to start", () => {
    const terminate = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            postMessage() {
                throw new Error("unavailable");
            }
            terminate = terminate;
        },
    );
    const { reference, state } = fixture();
    expect(budgetTable(state, "2026-01", "2026-03")).toEqual(
        budgetTable(reference, "2026-01", "2026-03"),
    );
    expect(terminate).toHaveBeenCalledOnce();
    vi.stubGlobal(
        "Worker",
        class {
            constructor() {
                throw new Error("Worker blocked");
            }
        },
    );
    const blocked = fixture();
    expect(budgetTable(blocked.state, "2026-01", "2026-03")).toEqual(
        budgetTable(blocked.reference, "2026-01", "2026-03"),
    );
});

it("falls back when the worker rejects a packet", async () => {
    vi.stubGlobal(
        "Worker",
        class {
            onmessage: (event: MessageEvent) => void = vi.fn();
            terminate = vi.fn();
            postMessage() {
                queueMicrotask(() => this.onmessage(new MessageEvent("message", { data: null })));
            }
        },
    );
    const { reference, state } = fixture();
    const grid = () => budgetTable(state, "2026-01", "2026-03");
    await suspend(grid);
    expect(grid()).toEqual(budgetTable(reference, "2026-01", "2026-03"));
    expect(balances(state)).toEqual({ 1: { accepted: "99877", delta: null } });
});

it("evicts old worker results without dropping pending actions", async () => {
    const replies = new Map<string, () => void>();
    vi.stubGlobal(
        "Worker",
        class {
            onmessage = vi.fn();
            terminate = vi.fn();
            postMessage(message: { id: number; action: string }) {
                if (!message.action) {
                    this.onmessage({ data: { basis: new Uint8Array(), balances: "{}" } });
                    return;
                }
                replies.set(message.action, () => {
                    this.onmessage({ data: { id: message.id, result: message.action } });
                });
            }
        },
    );
    const { ledger } = fixture();
    reportBasis(ledger, { grid: "grid", book: "book", balances: "balances" });
    const client = reports(ledger)!;
    const pending = suspend(() => client.execute("waiting"));
    for (let i = 0; i < 65; i++) {
        const key = String(i);
        const wait = suspend(() => client.execute(key));
        replies.get(key)!();
        await wait;
        expect(client.execute(key)).toBe(key);
    }
    expect(suspend(() => client.execute("waiting"))).toBe(pending);
    replies.get("waiting")!();
    await pending;
    expect(client.execute("waiting")).toBe("waiting");
    expect(client.execute("64")).toBe("64");
    const retry = suspend(() => client.execute("0"));
    replies.get("0")!();
    await retry;
    expect(client.execute("0")).toBe("0");
});

it("retries a new generation after failure without accepting the previous worker's basis", async () => {
    const replies: ((data: unknown) => void)[] = [];
    const grids: string[] = [];
    vi.stubGlobal(
        "Worker",
        class {
            onmessage = vi.fn();
            terminate = vi.fn();
            postMessage(request: { grid: string }) {
                grids.push(request.grid);
                replies.push((data) => {
                    this.onmessage(new MessageEvent("message", { data }));
                });
            }
        },
    );
    const first = fixture();
    const grid = (state: typeof first.state) => budgetTable(state, "2026-01", "2026-03");
    const failed = suspend(() => grid(first.state));
    replies[0]!(null);
    await failed;
    expect(grid(first.state)).toEqual(grid(first.reference));
    const next = fixture();
    const pending = suspend(() => grid(next.state));
    replies[0]!({ basis: new Uint8Array() });
    expect(suspend(() => grid(next.state))).toBe(pending);
    expect(reports(first.ledger)).toBeUndefined();
    const basis = next.ledger.budget_basis(grids[1]!);
    replies[1]!({ basis, balances: "{}" });
    await pending;
    expect(reports(next.ledger)?.read()?.basis).toBe(basis);
    expect(grid(next.state)).toEqual(grid(next.reference));
});

const open = { grid: "grid", book: "book", balances: "balances" };

it("transfers every page buffer in order and isolates the next ledger and grid", async () => {
    const send = vi.fn();
    const terminate = vi.fn();
    const basis = Uint8Array.of(42);
    vi.stubGlobal(
        "Worker",
        class {
            onmessage = vi.fn();
            terminate = terminate;
            postMessage(message: unknown, transfer?: ArrayBuffer[]) {
                send(message, transfer);
                if (transfer) this.onmessage({ data: { basis, balances: "{}" } });
            }
        },
    );
    const first = packetBytes(2);
    const seed = new LedgerPage(first);
    const rows = ledgerRows.parse(seed.window(0, 1));
    retainPage(seed, first);
    registerSeed(rows, seed);
    const ledger = takeSeed(rows)!;
    const last = packetBytes(2, 2);
    const page = new LedgerPage(last);
    retainPage(page, last);
    addReportPage(ledger, page);
    ledger.append(page);
    expect(reportBasis(ledger, open)).toBe(basis);
    expect(send).toHaveBeenCalledWith({ ...open, pages: [first, last] }, [
        first.buffer,
        last.buffer,
    ]);
    expect(reportBasis(ledger, { ...open, grid: "other" })).toBeUndefined();
    expect(reportBasis(new Ledger([]), open)).toBeUndefined();
    const old = reports(ledger)!;
    const waiting = suspend(() => old.execute("pending"));
    expect(reportBasis(fixture().ledger, open)).toBe(basis);
    expect(terminate).toHaveBeenCalledOnce();
    expect(old.read()).toBeUndefined();
    await waiting;
});

it("does not open a worker on unretained, missing or already consumed pages", () => {
    const bytes = packetBytes();
    const page = new LedgerPage(bytes);
    vi.stubGlobal("Worker", undefined);
    retainPage(page, bytes);
    const send = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            postMessage = send;
            terminate = vi.fn();
        },
    );
    const ledger = new Ledger([]);
    addReportPage(ledger, page, true);
    expect(reportBasis(ledger, open)).toBeUndefined();
    retainPage(page, bytes);
    addReportPage(ledger, page, true);
    addReportPage(ledger, page);
    const trailing = new LedgerPage(bytes);
    retainPage(trailing, bytes);
    addReportPage(ledger, trailing);
    expect(reportBasis(ledger, open)).toBeUndefined();
    expect(send).not.toHaveBeenCalled();
});

it("matches out-of-order replies by request ID and ignores unknown or duplicate replies", async () => {
    const send = vi.fn();
    let reply: (data: unknown) => void = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            onmessage = vi.fn();
            terminate = vi.fn();
            postMessage(message: unknown) {
                send(message);
                reply = (data) => this.onmessage({ data });
            }
        },
    );
    const { ledger } = fixture();
    const opening = suspend(() => reportBasis(ledger, open));
    reply({ basis: new Uint8Array(), balances: "{}" });
    await opening;
    const client = reports(ledger)!;
    const first = suspend(() => client.execute("a"));
    const second = suspend(() => client.execute("b"));
    expect(send).toHaveBeenNthCalledWith(2, { id: 1, action: "a" });
    expect(send).toHaveBeenNthCalledWith(3, { id: 2, action: "b" });
    reply({ id: 99, result: "unknown" });
    reply({ id: 2, result: "second" });
    await second;
    reply({ id: 2, result: "duplicate" });
    expect(client.execute("b")).toBe("second");
    expect(suspend(() => client.execute("a"))).toBe(first);
    reply({ id: 1, result: "first" });
    await first;
    expect(client.execute("a")).toBe("first");
});
