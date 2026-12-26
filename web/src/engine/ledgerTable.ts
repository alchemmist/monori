import type { LocalTable } from "./localTable.js";
import type { Transaction } from "../types.js";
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
    hiddenCount: integer,
    selectable: integer,
    pairs: z.record(z.string(), z.string()),
});
type Item = TransferTableItem | { kind: "split"; key: string; tx: EffectiveTransaction };
export function ledgerTable(
    ledger: Ledger,
    query: unknown,
    hidden: Transaction[] = [],
    local?: LocalTable,
) {
    const packed = local ? undefined : ledger.table(query);
    const summary: unknown = local ? local.header.summary : packed!.summary();
    const keys = local ? local.keys : packed!.keys();
    const { pairs, amount, selectable, ...stats } = table.parse(summary);
    type Key = string | number;
    function at(index: number) {
        const id = number(keys[2 * index]!),
            partner = number(keys[2 * index + 1]!);
        if (id < 0 || partner < 0) return null;
        return partner > 0 ? pairs[id]! : id;
    }
    const selectionKeys = {
        length: keys.length / 2,
        at,
        indexOf(id: number) {
            const target = BigInt(id);
            for (let i = 0; i < keys.length; i += 2) {
                // Expanded transfer legs use a negative row ID. A positive
                // partner marks a merged pair or a split child, not the row.
                if (keys[i + 1]! <= 0n && (keys[i] === target || keys[i] === -target)) return i / 2;
            }
            return -1;
        },
    };
    // Avoid allocating a Map and an array per transaction on every partial fill.
    // Only selection gestures need the reverse mapping.
    let positions: Map<Key, number> | undefined;
    const expandedLegs = new Map<number, number>();
    function index() {
        if (!positions) {
            positions = new Map();
            for (let i = 0; i < selectionKeys.length; i++) {
                const key = at(i);
                if (key !== null) positions.set(key, i);
                else if (keys[i * 2]! < 0n && keys[i * 2 + 1] === 0n)
                    expandedLegs.set(-number(keys[i * 2]!), i);
            }
        }
        return positions;
    }
    const selectionMembers = {
        size: selectable,
        keys: () => index().keys(),
        has: (key: Key) => index().has(key),
        get(key: Key) {
            if (typeof key === "number") return key;
            const i = index().get(key)! * 2;
            return [number(keys[i]!), number(keys[i + 1]!)];
        },
    };
    function lookup(id: number) {
        const row: unknown = ledger.lookup(BigInt(id));
        if (row === null) return hidden.find((t) => t.id === id);
        return ledgerRows.parse([row])[0];
    }
    function read(id: number) {
        return lookup(id)!;
    }
    function slice(start: number, end: number) {
        const rows: Item[] = [];
        const visible = local?.window(start, end);
        for (let i = start; i < Math.min(end, selectionKeys.length); i++) {
            const id = number(keys[i * 2]!),
                partner = number(keys[i * 2 + 1]!);
            const tx = visible?.get(id) ?? read(Math.abs(id));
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
        const position = (key: Key) => index().get(key) ?? expandedLegs.get(Number(key))!;
        const ordered = Array.from(selected).sort((a, b) => position(a) - position(b));
        for (const key of ordered) {
            const member = selectionMembers.get(key);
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
        lookup,
        bulk,
        slice,
    };
}
