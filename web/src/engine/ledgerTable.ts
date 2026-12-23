import { z } from "zod";
import type { Ledger } from "../../mfk/mfk_wasm.js";
import { ledgerRows } from "./ledger.js";
import { number } from "./kernel.js";
import { splitPartTransaction, type EffectiveTransaction } from "./splits.js";
import type { TransferTableItem } from "./transfers.js";

export const facets = z.object({
    cards: z.array(z.string()),
    currencies: z.array(z.string()),
    accounts: z.array(z.number()),
    refunds: ledgerRows,
});
const integer = z.number().int();
const table = z.object({
    count: integer,
    total: integer,
    amountBounds: z.tuple([integer, integer]).nullable(),
    amount: z.string(),
    transferCount: integer,
    keys: z.array(integer),
    pairs: z.record(z.string(), z.string()),
});
type Item = TransferTableItem | { kind: "split"; key: string; tx: EffectiveTransaction };
export function ledgerTable(ledger: Ledger, query: unknown) {
    const { keys, pairs, amount, ...stats } = table.parse(ledger.table(query));
    const selectionMembers = new Map<string | number, number | number[]>();
    const selectionKeys: (string | number | null)[] = [];
    for (let i = 0; i < keys.length; i += 2) {
        const id = keys[i]!,
            partner = keys[i + 1]!;
        if (id < 0 || partner < 0) selectionKeys.push(null);
        else if (partner) {
            const key = pairs[id]!;
            selectionMembers.set(key, [id, partner]);
            selectionKeys.push(key);
        } else {
            selectionMembers.set(id, id);
            selectionKeys.push(id);
        }
    }
    function read(id: number) {
        return ledgerRows.parse([ledger.lookup(BigInt(id))])[0]!;
    }
    function slice(start: number, end: number) {
        const rows: Item[] = [];
        for (let i = start; i < Math.min(end, selectionKeys.length); i++) {
            const id = keys[i * 2]!,
                partner = keys[i * 2 + 1]!;
            const tx = read(Math.abs(id));
            if (id < 0 && partner) {
                const part = tx.splits![partner - 1]!;
                rows.push({
                    kind: "split",
                    key: `s${part.id}`,
                    tx: splitPartTransaction(tx, part),
                });
            } else if (id < 0) rows.push({ kind: "leg", key: `l${tx.id}`, tx });
            else if (partner > 0) {
                const incoming = read(partner);
                rows.push({
                    kind: "transfer",
                    key: `x${pairs[id]!}`,
                    transferId: pairs[id]!,
                    out: tx,
                    in: incoming,
                    amount: incoming.amount,
                });
            } else rows.push({ kind: "tx", key: `t${id}`, tx });
        }
        return rows;
    }
    function selectedIds(selected: Set<number | string>) {
        const ids: number[] = [];
        for (const key of selectionKeys) {
            if (key === null || !selected.has(key)) continue;
            const member = selectionMembers.get(key)!;
            if (Array.isArray(member)) ids.push(...member);
            else ids.push(member);
        }
        return ids;
    }
    function selectedRows(selected: Set<number | string>) {
        return selectedIds(selected).map(read);
    }
    function bulk(selected: Set<number | string>) {
        const ids = selectedIds(selected);
        const { amount, splittable } = z
            .object({ amount: z.string(), splittable: z.boolean() })
            .parse(ledger.selection(BigInt64Array.from(ids, BigInt)));
        return { ids, amount: number(amount), splittable, read: () => ids.map(read) };
    }
    return {
        ...stats,
        amount: number(amount),
        selectionKeys,
        selectionMembers,
        selectedRows,
        bulk,
        slice,
    };
}
