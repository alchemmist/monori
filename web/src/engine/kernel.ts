import { reportingAccounts } from "./reported.js";
import { convertAmount } from "../money.js";
import { remember } from "./reportCache.js";
import { reportBasis, reports } from "./reportWorker.js";
import { reportSources, ledgers, nativeSnapshots, partialSnapshots } from "./ledger.js";
import { durations } from "../loadTrace.js";
import { z } from "zod";
import init, { BudgetBasis, calculate, Session } from "../../mfk/mfk_wasm.js";
import type { BudgetCell, BudgetView, Snapshot } from "../types.js";

let ready: Promise<void> | undefined;

// Keep synchronous financial operations behind the store's snapshot commit.
export function ensureKernelReady() {
    if (!ready) {
        const start = performance.now();
        ready = init().then(() => {
            durations.wasm = performance.now() - start;
        });
        void ready.catch(() => {
            ready = undefined;
        });
    }
    return ready;
}

function canonicalMinor(value: string) {
    return /^(?:0|-?[1-9]\d*)$/.test(value);
}
const minor = z.string().refine(canonicalMinor);
export const amounts = z.record(z.string(), minor);
export const fraction = z.tuple([minor, minor]).nullable();
const totals = z.object({ income: minor, expense: minor, net: minor, savings: fraction });
export const annual = z.record(
    z.string(),
    totals.extend({ average_expense: fraction.unwrap(), months: z.number().int().positive() }),
);
const matrix = z.object({ top: z.array(z.string()), other: amounts, years: amounts, total: minor });
const stats = z.object({
    median: minor,
    count: z.number().int(),
    largest: z
        .object({ fact: z.string(), date: z.string(), description: z.string(), amount: minor })
        .nullable(),
    day: z.array(minor),
    weekday: z.array(minor),
    merchants: z.array(
        z.object({ name: z.string(), fullName: z.string(), total: minor, count: z.number().int() }),
    ),
});
const analytics = z.object({
    monthly: z.record(
        z.string(),
        z.object({ income: minor, expense: minor, cumulative_net: minor }),
    ),
    totals,
    categories: z.record(z.string(), z.object({ months: amounts, years: amounts, total: minor })),
    expense_matrix: matrix,
    income_matrix: matrix,
    income: stats,
    expense: stats,
});
const cell = z.object({
    assigned: minor,
    outflow: minor,
    balance: minor,
    spent: minor,
    goal: z
        .object({ funded: minor, target: minor, percent: z.number().int(), status: z.string() })
        .optional(),
});
const month = z.object({
    assigned: minor,
    income: minor,
    inflow: minor,
    available: minor,
    refunds: minor,
    overspent: minor,
    cash_deficit: minor,
    categories: z.record(z.string(), cell),
    groups: z.record(z.string(), z.object({ assigned: minor, outflow: minor, positive: minor })),
});
const effects = z.object({
    budget: z.object({ months: z.record(z.string(), month) }),
    analytics,
    activity: z
        .array(z.object({ category: z.string(), date: z.string(), signed: minor }))
        .default([]),
});
type Effects = z.infer<typeof effects>;
const diagnostic = z.object({ error: z.object({ code: z.string(), fact: z.string().optional() }) });
export function number(text: string | bigint): number {
    const value = Number(text);
    if (!Number.isSafeInteger(value)) throw new RangeError(`Unrepresentable MFK value: ${text}`);
    return value;
}
export function period(year: number, month: number) {
    return `${year}-${String(month).padStart(2, "0")}`;
}
function encode(input: unknown) {
    return JSON.stringify(input, (_key, value: unknown) => {
        if (typeof value === "number" && !Number.isSafeInteger(value))
            throw new RangeError("MFK inputs require safe integers");
        return value;
    });
}
function read(result: string) {
    const parsed: unknown = JSON.parse(result);
    const error = diagnostic.safeParse(parsed);
    if (error.success)
        throw new Error(`MFK ${error.data.error.code}: ${error.data.error.fact ?? "request"}`);
    return parsed;
}
const decimalResult = z.union([
    z.object({ value: minor }),
    z.object({
        value: z.never().optional(),
        error: z.object({ code: z.enum(["invalid_amount", "overflow"]) }),
    }),
]);
export function decimalMinor(decimal: string): number | null {
    const result = decimalResult.parse(JSON.parse(calculate(encode({ decimal }))));
    const amount = Number(result.value);
    return Number.isSafeInteger(amount) ? amount : null;
}
export function utility<T>(schema: z.ZodType<T>, input: unknown): T {
    const result = z.object({ value: z.unknown() }).parse(read(calculate(encode(input))));
    return schema.parse(result.value);
}
export function ratio(pair: z.infer<typeof fraction>) {
    return pair ? number(pair[0]) / number(pair[1]) : null;
}
type ReportFilter = { reportAccount?: number; reportAsOf?: string };
const books = new WeakMap<
    Snapshot,
    {
        floor: string;
        session: Session;
        dispose: () => void;
        results: Map<string, Effects>;
        reports: Map<string, z.infer<typeof analytics>>;
        dashboard?: { action: string; value: z.infer<typeof dashboardSchema> };
        bounds?: { first: string; last: string };
    }
>();
export function historyIncomplete(snapshot: Snapshot) {
    return (
        partialSnapshots.has(snapshot) ||
        (!nativeSnapshots.has(snapshot) &&
            (snapshot.transactionsTotal ?? 0) > snapshot.transactions.length)
    );
}
function compile(snapshot: Snapshot, floor: string, grid = false) {
    const { accounts, groups, categories, transactionsTotal, transfers, baseCurrency } = snapshot;
    const metadata = {
        accounts: reportingAccounts(accounts, baseCurrency, snapshot.rates),
        baseCurrency,
        groups,
        categories,
        transactionsTotal,
        transfers,
        ...(grid ? {} : { budgets: snapshot.budgets }),
    };
    const ledger =
        nativeSnapshots.get(snapshot) ??
        (transactionsTotal === snapshot.transactions.length
            ? ledgers.get(snapshot.transactions)
            : undefined);
    if (ledger) return ledger.session(encode({ snapshot: metadata, floor }));
    return new Session(
        encode({ snapshot: { ...metadata, transactions: snapshot.transactions }, floor }),
    );
}
function open(snapshot: Snapshot, floor: string) {
    snapshot = reportSources.get(snapshot) ?? snapshot;
    let cached = books.get(snapshot);
    if (!cached || cached.floor !== floor) {
        cached?.dispose();
        let session: Session | undefined;
        cached = {
            dispose: () => session?.free(),
            get session() {
                return (session ??= compile(snapshot, floor));
            },
            floor,
            results: new Map(),
            reports: new Map(),
        };
        books.set(snapshot, cached);
    }
    return cached;
}
function context(from: string, through: string) {
    return { from, through, as_of: "9999-12-31", known_at: "9999-12-31" };
}
function query(
    snapshot: Snapshot & ReportFilter,
    options: {
        from?: string;
        through?: string;
        floor?: string;
        category?: number | undefined;
        account?: number;
        limit?: number;
        activity?: boolean;
    } = {},
) {
    const floor = options.floor ?? "0001-01";
    const book = open(snapshot, floor);
    let from = options.from ?? floor;
    let through = options.through ?? from;
    if (options.from === undefined) {
        book.bounds ??= ledgerBounds(snapshot, floor);
        from = book.bounds.first;
        through = options.through ?? book.bounds.last;
    }
    return {
        book,
        parameters: {
            ...context(from, through),
            ...(snapshot.reportAsOf !== undefined
                ? { as_of: snapshot.reportAsOf, known_at: snapshot.reportAsOf }
                : {}),
            category: options.category?.toString(),
            account: (options.account ?? snapshot.reportAccount)?.toString(),
            limit: options.limit,
            activity: options.activity,
        },
    };
}
function ledgerBounds(snapshot: Snapshot, floor: string) {
    const bounds = nativeSnapshots.get(snapshot)?.bounds();
    if (bounds)
        return {
            first: bounds[0]?.slice(0, 7) ?? floor,
            last: bounds.at(-1)?.slice(0, 7) ?? floor,
        };
    let first = snapshot.transactions[0]?.date.slice(0, 7) ?? floor;
    let last = first;
    for (const transaction of snapshot.transactions) {
        const period = transaction.date.slice(0, 7);
        // Stryker disable next-line EqualityOperator: assigning an equal month leaves the bound unchanged.
        if (period < first) first = period;
        // Stryker disable next-line EqualityOperator: assigning an equal month leaves the bound unchanged.
        if (period > last) last = period;
    }
    return { first, last };
}
function nativeResult(snapshot: object, floor: string, key: string): string | undefined {
    if (floor !== "0001-01") return undefined;
    return reports(nativeSnapshots.get(snapshot))?.execute(key);
}
export function economicReport(...args: Parameters<typeof query>) {
    const { book, parameters } = query(...args);
    const key = encode({ analytics: parameters });
    let report = book.reports.get(key);
    if (!report) {
        const native = nativeResult(args[0], book.floor, key);
        const raw = read(native ?? book.session.execute(key));
        report = z.object({ value: analytics }).parse(raw).value;
        remember(book.reports, key, report);
    }
    return report;
}
export function project(...args: Parameters<typeof query>) {
    const { book, parameters } = query(...args);
    const key = encode({ project: parameters });
    let result = book.results.get(key);
    if (!result) {
        const native = nativeResult(args[0], book.floor, key);
        const raw = read(native ?? book.session.execute(key));
        result = z.object({ effects }).parse(raw).effects;
        remember(book.results, key, result);
    }
    return result;
}
type GridBasis = Pick<BudgetView, "original" | "packet">;
const bases = new WeakMap<GridBasis, BudgetBasis>();
const nativeBases = new WeakMap<object, { floor: string; view: GridBasis }>();
function viewTable(view: GridBasis, budgets: BudgetCell[], through: string) {
    const start = performance.now();
    let basis = bases.get(view);
    if (!basis) {
        basis = new BudgetBasis(view.packet);
        bases.set(view, basis);
    }
    if (budgets === view.original.budgets) {
        const table = basis.table(through, []);
        durations.grid ||= performance.now() - start;
        return table;
    }
    const key = (cell: BudgetCell) => `${cell.categoryId}/${cell.year}/${cell.month}`;
    const original = new Map(view.original.budgets.map((cell) => [key(cell), cell]));
    const changes: bigint[] = [];
    function add(cell: BudgetCell, amount: number) {
        for (const n of [cell.categoryId, cell.year, cell.month, amount]) {
            if (!Number.isSafeInteger(n)) throw new RangeError("MFK inputs require safe integers");
            changes.push(BigInt(n));
        }
    }
    for (const cell of budgets) {
        const id = key(cell);
        if (original.get(id)?.amount !== cell.amount) add(cell, cell.amount);
        original.delete(id);
    }
    for (const cell of original.values()) add(cell, 0);
    return basis.table(through, changes);
}
const grids = new WeakMap<
    object,
    {
        inputs: readonly unknown[];
        session: Session;
        last?: { action: string; table: BigInt64Array };
    }
>();
export function budgetTable(snapshot: Snapshot, floor: string, through: string) {
    if (snapshot.budgetView) return viewTable(snapshot.budgetView, snapshot.budgets, through);
    const { accounts, groups, categories, transactionsTotal, transfers, budgets, baseCurrency } =
        snapshot;
    const ledger = nativeSnapshots.get(snapshot);
    if (ledger) {
        const existing = nativeBases.get(ledger);
        if (existing?.floor === floor) return viewTable(existing.view, budgets, through);
        const metadata = {
            accounts: reportingAccounts(accounts, baseCurrency, snapshot.rates),
            baseCurrency,
            groups,
            categories,
            transactionsTotal,
            transfers,
            budgets,
        };
        const packet = reportBasis(ledger, {
            grid: encode({ snapshot: metadata, floor }),
            book: encode({ snapshot: metadata, floor: "0001-01" }),
            balances: encode({
                balances: { snapshot: { accounts, transactionsTotal }, actual: {} },
            }),
        });
        if (packet) {
            const view = { packet, original: snapshot };
            const result = viewTable(view, budgets, through);
            nativeBases.set(ledger, { floor, view });
            return result;
        }
    }
    const action = encode({ budget_grid: { context: context(floor, through), budgets } });
    const key = ledger ?? snapshot.transactions;
    const inputs = [
        floor,
        accounts,
        groups,
        categories,
        transactionsTotal,
        transfers,
        baseCurrency,
        snapshot.rates,
    ];
    const cached = grids.get(key);
    let grid: NonNullable<typeof cached>;
    if (!cached || inputs.some((input, i) => input !== cached.inputs[i])) {
        grid = { inputs, session: compile(snapshot, floor, true) };
        grids.set(key, grid);
    } else grid = cached;
    if (grid.last?.action !== action) {
        grid.last = { action, table: grid.session.budget_table(action) };
    }
    return grid.last.table;
}
export function balances(
    snapshot: {
        accounts: { id: number; openingBalance?: number; currency?: string }[];
        rates?: Snapshot["rates"];
        transactionsTotal?: number;
        transactions: Snapshot["transactions"];
    },
    actual: Record<number, number> = {},
) {
    const schema = z.record(z.string(), z.object({ accepted: minor, delta: minor.nullable() }));
    const ledger = nativeSnapshots.get(snapshot) ?? ledgers.get(snapshot.transactions);
    if (ledger) {
        if (nativeSnapshots.has(snapshot) && !Object.keys(actual).length) {
            const cached = reports(ledger)?.read()?.balances;
            if (cached !== undefined) return schema.parse(read(cached));
        }
        const transactionsTotal =
            "transactionsTotal" in snapshot
                ? snapshot.transactionsTotal
                : snapshot.transactions.length;
        return schema.parse(
            read(
                ledger.balances(
                    encode({
                        balances: {
                            snapshot: { accounts: snapshot.accounts, transactionsTotal },
                            actual,
                        },
                    }),
                ),
            ),
        );
    }
    const { accounts, rates, transactionsTotal } = snapshot;
    const currencies = new Map(accounts.map((a) => [a.id, a.currency]));
    const transactions = snapshot.transactions.map((t) => {
        const target = currencies.get(t.accountId);
        if (
            t.accountAmount != null ||
            t.currency == null ||
            target == null ||
            t.currency === target
        )
            return t;
        return { ...t, accountAmount: convertAmount(t.amount, t.currency, target, rates ?? []) };
    });
    return utility(schema, {
        balances: { snapshot: { accounts, transactions, transactionsTotal }, actual },
    });
}

/** Preview against the already projected balance without replaying the ledger on each keystroke. */
export function reconciliationDelta(id: number, accepted: number, actual: number): number | null {
    const result = balances(
        { accounts: [{ id, openingBalance: accepted }], transactions: [] },
        { [id]: actual },
    );
    const delta = Number(minor.parse(result[id]!.delta));
    return Number.isSafeInteger(delta) ? delta : null;
}

const dashboardSchema = z.object({
    cumulative: amounts,
    groups: z.record(z.string(), amounts),
    rates: z.record(z.string(), fraction),
    netYtd: minor,
    saved12: minor,
    savings: fraction,
    average: fraction,
    runway: fraction,
    current: minor,
    previous: minor,
    daily: fraction,
    forecast: fraction,
});
export function dashboard(
    snapshot: Snapshot & { reportAccount?: number },
    now: Date,
    cumulative: string[],
    stack: string[],
) {
    const today = `${period(now.getFullYear(), now.getMonth() + 1)}-${String(now.getDate()).padStart(2, "0")}`;
    const action = encode({
        dashboard: { today, account: snapshot.reportAccount?.toString(), cumulative, stack },
    });
    const book = open(snapshot, "0001-01");
    if (book.dashboard?.action !== action) {
        const value = z
            .object({ value: dashboardSchema })
            .parse(
                read(nativeResult(snapshot, book.floor, action) ?? book.session.execute(action)),
            ).value;
        book.dashboard = { action, value };
    }
    const { value } = book.dashboard;
    return {
        cumulative: value.cumulative,
        groups: value.groups,
        rates: Object.fromEntries(Object.entries(value.rates).map(([k, r]) => [k, ratio(r)])),
        netYtd: number(value.netYtd),
        saved12: number(value.saved12),
        savingsRate: (ratio(value.savings) ?? 0) * 100,
        exp12avg: ratio(value.average) ?? 0,
        runway: ratio(value.runway),
        cur: { expense: number(value.current) },
        prev: { expense: number(value.previous) },
        dailyRate: ratio(value.daily)!,
        forecast: ratio(value.forecast)!,
    };
}

export function previewAssignments(snapshot: Snapshot, start: string, commands: unknown[]) {
    const action = { preview: { context: context(start, start), compact: true, commands } };
    return z
        .object({
            assignments: z.array(
                z.object({ period: z.string(), category: z.string(), amount: minor }),
            ),
        })
        .parse(read(open(snapshot, start).session.execute(encode(action)))).assignments;
}
