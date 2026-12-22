import { Ledger, type LedgerPage } from "../../mfk/mfk_wasm.js";
import type { Transaction, TransactionPage } from "../types.js";

export const ledgers = new WeakMap<Transaction[], Ledger>();
const seeds = new WeakMap<Transaction[], Ledger>();
export function registerSeed(rows: Transaction[], page: LedgerPage) {
    const total = page.total();
    const ledger = new Ledger([]);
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
