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
import { nativeSnapshot, ledgerRows, withBudgets } from "./ledger.js";
import { balances, project, budgetTable, dashboard, economicReport } from "./kernel.js";
import { buildSnapshot } from "../test/render.js";

function fixture() {
    const bytes = Uint8Array.from(
        atob("TUZLTAIDAQYKMjAyNi0wMy0wMfUBAfUBAfUBBtCn0LDQuQAABm1hbnVhbAAAAQQCAAAAAAAAAAAA"),
        (c) => c.charCodeAt(0),
    );
    bytes[5] = 1;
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
    const grid = () => budgetTable(state, "2026-01", "2026-03");
    await suspend(grid);
    expect(grid()).toEqual(budgetTable(reference, "2026-01", "2026-03"));
    expect(balances(state)).toEqual(balances(reference));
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
    const local = vi.spyOn(ledger, "session");
    const materialize = vi.spyOn(ledger, "window");
    expect(budgetTable(withBudgets(state, budgets), "2026-01", "2026-03")).toEqual(
        budgetTable({ ...reference, budgets }, "2026-01", "2026-03"),
    );
    expect(local).not.toHaveBeenCalled();
    expect(materialize).not.toHaveBeenCalled();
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
    vi.stubGlobal(
        "Worker",
        class {
            postMessage() {
                throw new Error("unavailable");
            }
            terminate = vi.fn();
        },
    );
    const { reference, state } = fixture();
    expect(budgetTable(state, "2026-01", "2026-03")).toEqual(
        budgetTable(reference, "2026-01", "2026-03"),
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
