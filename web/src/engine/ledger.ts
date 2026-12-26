import { addReportPage } from "./reportWorker.js";
import { z } from "zod";
import { transactionPageSchema } from "../apiSchemas.js";
import { Ledger, type LedgerPage } from "../../mfk/mfk_wasm.js";
import type { Snapshot, Transaction, TransactionPage } from "../types.js";

export const revisions = new WeakMap<Snapshot | TransactionPage, string>();
export const ledgers = new WeakMap<Transaction[], Ledger>();
const seeds = new WeakMap<Transaction[], Ledger>();
export function registerSeed(rows: Transaction[], page: LedgerPage) {
    const total = page.total();
    const ledger = new Ledger([]);
    addReportPage(ledger, page, true);
    ledger.append(page);
    if (total === rows.length) ledgers.set(rows, ledger);
    else seeds.set(rows, ledger);
}
export const packets = new WeakMap<TransactionPage, LedgerPage>();

// Only publish an index for an unmodified, complete generation. Optimistic
// edits and JSON-only servers keep using the normal snapshot compiler.
export class LedgerFill {
    private ledger?: Ledger;
    private valid = true;
    private count: number;
    constructor(
        private expected: Transaction[],
        private readonly total: number,
    ) {
        this.count = expected.length;
    }
    append(page: TransactionPage) {
        if (!this.valid) return;
        const packet = packets.get(page);
        if (!packet || page.total !== this.total) {
            this.valid = false;
            return;
        }
        packets.delete(page);
        try {
            this.ledger ??= seeds.get(this.expected) ?? new Ledger(this.expected);
            seeds.delete(this.expected);
            this.count += packet.count();
            this.ledger.append(packet);
        } catch {
            this.valid = false;
        }
    }
    commit(previous: Transaction[], next: Transaction[], done: boolean) {
        if (previous !== this.expected || this.count !== next.length) this.valid = false;
        this.expected = next;
        if (done && this.valid && this.ledger && this.count === this.total)
            ledgers.set(next, this.ledger);
    }
}

export const ledgerRows = z.array(
    transactionPageSchema.shape.rows.element
        .extend({
            bankUrl: z.string().nullable(),
            card: z.string(),
            currency: z.string(),
            refundPartId: z.string().nullable(),
        })
        .transform(({ bankUrl, refundPartId, card, currency, ...row }) => ({
            ...row,
            ...(bankUrl == null ? {} : { bankUrl }),
            ...(refundPartId == null ? {} : { refundPartId }),
            ...(card ? { card } : {}),
            ...(currency ? { currency } : {}),
        })),
);

export const nativeSnapshots = new WeakMap<object, Ledger>();
export function peekSeed(rows: Transaction[]) {
    return seeds.get(rows);
}
export function takeSeed(rows: Transaction[], keepSeed = false) {
    const seed = seeds.get(rows);
    // The append target may be partially populated when a window hydration fails.
    if (keepSeed && seed) seeds.set(rows, new Ledger(rows));
    else seeds.delete(rows);
    return seed;
}

// A projection can consume the complete Rust ledger without first creating
// thousands of JS objects. Only legacy row readers trigger this accessor.
export const partialSnapshots = new WeakMap<object, { loaded: number; ledger: Ledger }>();
export function nativeSnapshot(
    seed: Snapshot,
    ledger: Ledger,
    total: number,
    progress?: { loaded: number; current: () => number },
): Snapshot {
    let rows: Transaction[] | undefined;
    const result = {
        ...seed,
        transactionsTotal: total,
        get transactions() {
            if (!rows) {
                rows = ledgerRows.parse(
                    progress
                        ? ledger.window(progress.current() - progress.loaded, progress.loaded)
                        : ledger.window(0, total),
                );
                if (!progress) ledgers.set(rows, ledger);
            }
            return rows;
        },
    };
    if (progress) partialSnapshots.set(result, { loaded: progress.loaded, ledger });
    else nativeSnapshots.set(result, ledger);
    return result;
}

export function withBudgets(snapshot: Snapshot, budgets: Snapshot["budgets"]): Snapshot {
    const ledger = nativeSnapshots.get(snapshot);
    if (!ledger) return { ...snapshot, budgets };
    const { accounts, groups, categories, transfers, connections, transactionsTotal } = snapshot;
    const base: Snapshot = {
        accounts,
        groups,
        categories,
        transfers,
        budgets,
        transactions: [],
    };
    if (connections) base.connections = connections;
    if (snapshot.baseCurrency != null) base.baseCurrency = snapshot.baseCurrency;
    if (snapshot.rates) base.rates = snapshot.rates;
    return nativeSnapshot(base, ledger, transactionsTotal!);
}

export const reportSources = new WeakMap<Snapshot, Snapshot>();

export function scopedReport(
    snapshot: Snapshot,
    scope: { reportAccount?: number; reportAsOf?: string },
) {
    const result = createReportScope(snapshot, scope);
    reportSources.set(result, reportSources.get(snapshot) ?? snapshot);
    return result;
}
function createReportScope(
    snapshot: Snapshot,
    scope: { reportAccount?: number; reportAsOf?: string },
) {
    const ledger = nativeSnapshots.get(snapshot);
    if (!ledger) return { ...snapshot, ...scope };
    const { accounts, groups, categories, transfers, budgets, transactionsTotal } = snapshot;
    const result = {
        accounts,
        groups,
        categories,
        transfers,
        budgets,
        ...(snapshot.baseCurrency != null && { baseCurrency: snapshot.baseCurrency }),
        ...(snapshot.rates && { rates: snapshot.rates }),
        ...scope,
        transactionsTotal: transactionsTotal!,
        get transactions() {
            return snapshot.transactions;
        },
    };
    nativeSnapshots.set(result, ledger);
    return result;
}

export function transactionDate(snapshot: Snapshot, fact: string) {
    const ledger = nativeSnapshots.get(snapshot) ?? partialSnapshots.get(snapshot)?.ledger;
    if (!ledger) return snapshot.transactions.find((t) => t.id === Number(fact))?.date;
    if (!/^\d+$/.test(fact)) return;
    return z
        .object({ date: z.string() })
        .nullable()
        .parse(ledger.lookup(BigInt(fact)))?.date;
}
