/**
 * Transfers as the ledger sees them — pure functions, no I/O.
 *
 * In the database a transfer is still two transactions; the `transfers` entity
 * only says the two belong together. Everything downstream needs one of two
 * views of that: the analytics and budget engines want the legs to disappear,
 * and the transactions table wants them collapsed into a single row.
 */

/** The one place that decides a transaction is part of a transfer. Moving money
 * between your own accounts is neither income nor spending, so every total that
 * is about income or spending has to ask this first. */
export function isTransfer<T extends { transferId?: string | null | undefined }>(
    t: T,
): t is T & { transferId: string } {
    return t.transferId != null;
}

/**
 * Collapse the legs of each transfer in `rows` into one item.
 *
 * `rows` is the visible (already filtered and sorted) list; `all` is every
 * transaction the snapshot holds, because a filter can hide one leg while the
 * other stays on screen and the merged row still needs both sides to say where
 * the money went.
 *
 * Returns items of three shapes:
 *   {kind: "tx", key, tx}
 *   {kind: "transfer", key, transferId, out, in: inLeg, amount}
 *   {kind: "leg", key, tx}          — a leg of an expanded transfer
 * A transfer takes the position of whichever leg came first in `rows`. A leg
 * whose partner is missing from `all` (the ledger loads newest-first, so an old
 * partner may not have streamed in yet) stays an ordinary row.
 *
 * `expanded` is the set of transfer ids the user has opened up; their legs are
 * emitted right after the merged row. Every item is one table row of the same
 * height, which is what lets the caller keep windowing on a fixed row height.
 */
export type TransferTableItem =
    | { kind: "tx" | "leg"; key: string; tx: Transaction }
    | {
          kind: "transfer";
          key: string;
          transferId: string;
          out: Transaction;
          in: Transaction;
          amount: number;
      };

export type LedgerSort = {
    column: "Date" | "Amount";
    direction: "ascending" | "descending";
} | null;

function rowAmount(row: TransferTableItem) {
    return row.kind === "transfer" ? row.amount : row.tx.amount;
}

function rowDate(row: TransferTableItem) {
    return row.kind === "transfer" ? row.out.date : row.tx.date;
}

export function mergeTransferRows(
    rows: Transaction[],
    all: Transaction[] = rows,
    expanded: Set<string> = new Set(),
    sort: LedgerSort = null,
): TransferTableItem[] {
    const legs = transferLegs(all);

    const emitted = new Set<string>();
    const groups: TransferTableItem[][] = [];
    for (const t of rows) {
        if (!isTransfer(t)) {
            groups.push([{ kind: "tx", key: `t${t.id}`, tx: t }]);
            continue;
        }
        if (emitted.has(t.transferId)) continue;
        const pair = legs.get(t.transferId) ?? [];
        const out = pair.find((leg) => leg.amount < 0);
        const inLeg = pair.find((leg) => leg.amount > 0);
        if (pair.length !== 2 || !out || !inLeg) {
            groups.push([{ kind: "tx", key: `t${t.id}`, tx: t }]);
            continue;
        }
        emitted.add(t.transferId);
        const group: TransferTableItem[] = [
            {
                kind: "transfer",
                key: `x${t.transferId}`,
                transferId: t.transferId,
                out,
                in: inLeg,
                amount: inLeg.amount,
            },
        ];
        if (expanded.has(t.transferId)) {
            group.push({ kind: "leg", key: `l${out.id}`, tx: out });
            group.push({ kind: "leg", key: `l${inLeg.id}`, tx: inLeg });
        }
        groups.push(group);
    }
    // Sort whole groups so expanded legs follow their parent even for tied values.
    if (sort) {
        groups.sort((a, b) => {
            const order =
                sort.column === "Amount"
                    ? rowAmount(a[0]!) - rowAmount(b[0]!)
                    : rowDate(a[0]!).localeCompare(rowDate(b[0]!));
            return sort.direction === "ascending" ? order : -order;
        });
    }
    return groups.flat();
}

/** The date a merged row shows: the outgoing leg's, since that is when the
 * money left. Both legs' dates are handed back so the row can say so when the
 * bank posted them on different days. */
export function transferDates(item: {
    out: Pick<Transaction, "date">;
    in: Pick<Transaction, "date">;
}) {
    const from = item.out.date.slice(0, 10);
    const to = item.in.date.slice(0, 10);
    return { date: item.out.date, sameDay: from === to };
}
import type { Transaction } from "../types.js";

function transferLegs(all: Transaction[]) {
    const legs = new Map<string, Transaction[]>();
    for (const t of all) {
        if (!isTransfer(t)) continue;
        const pair = legs.get(t.transferId) ?? [];
        pair.push(t);
        legs.set(t.transferId, pair);
    }

    return legs;
}
