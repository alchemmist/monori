import { expect, it, vi } from "vitest";
import { Ledger, LedgerPage } from "../../mfk/mfk_wasm.js";
import { LedgerFill, ledgers, packets, registerSeed } from "./ledger.js";
import { budgetTable, project } from "./kernel.js";
import { buildSnapshot } from "../test/render.js";
import type { Transaction, TransactionPage } from "../types.js";

function fixture() {
    const packet = Uint8Array.from(
        atob(
            "TUZLTAEDAgQKMjAyNi0wMi0wMWQG0KfQsNC5AAAGbWFudWFsAAABCgIAAQIBA2FiYwADUlVCBDEyMzQBE2h0dHBzOi8vZXhhbXBsZS5vcmcAAAIKMjAyNi0wMi0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAAIAAAABBAAAAAIGAQNhYmMKxwEACAEDeHl6BC0AAQEyZA==",
        ),
        (c) => c.charCodeAt(0),
    );
    const native = new LedgerPage(packet);
    const page: TransactionPage = { total: 3, rows: native.window(0, 2) as Transaction[] };
    packets.set(page, native);
    const seed: Transaction[] = [
        {
            ...page.rows[1]!,
            id: 3,
            date: "2026-03-01",
            categoryId: 2,
            splits: [],
            refundAmounts: {},
            refundIds: [],
        },
    ];
    const all = [...page.rows].reverse().concat(seed);
    return { seed, page, all };
}

it("uses the native ledger for reports and grids without re-encoding transaction history", () => {
    const { seed, page, all } = fixture();
    const fill = new LedgerFill(seed, 3);
    fill.append(page);
    fill.commit(seed, all, true);
    const index = ledgers.get(all)!;
    expect(index.lookup(1n)).toMatchObject({ description: "Чай" });
    expect(Array.from(index.select({ query: "  ЧАЙ ", categories: [5], accounts: [1] }))).toEqual([
        1, 0,
    ]);
    expect(
        Array.from(
            index.select({
                query: "#1",
                dates: ["2026-02-01", "2026-02-01"],
                currencies: ["RUB"],
                accountCurrencies: [[1, "RUB"]],
            }),
        ),
    ).toEqual([0]);
    expect(Array.from(index.select({ query: "#2", cards: ["1234"] }))).toEqual([1]);
    expect(Array.from(index.select({ uncategorized: true }))).toEqual([]);
    expect(Array.from(index.select({ query: "#2", accounts: [2] }))).toEqual([]);
    const session = vi.spyOn(index, "session");
    const base = buildSnapshot();
    base.categories.push({ ...base.categories[1]!, id: 5 });
    const state = { ...base, transactions: all, transactionsTotal: 3 };
    const copy = { ...state, transactions: [...all] };
    expect(project(state)).toEqual(project(copy));
    expect(budgetTable(state, "2026-01", "2026-03")).toEqual(
        budgetTable(copy, "2026-01", "2026-03"),
    );
    expect(session).toHaveBeenCalledTimes(2);
    for (const [metadata] of session.mock.calls) expect(metadata).not.toContain("Чай");
    expect(() =>
        index.session(JSON.stringify({ floor: "2026-01", snapshot: { transactionsTotal: 4 } })),
    ).toThrow();
});

it("does not bind stale pages, overlaps or mixed representations to an edited snapshot", () => {
    const { seed, page, all } = fixture();
    const fill = new LedgerFill(seed, 3);
    fill.append(page);
    fill.commit([...seed], all, true);
    expect(ledgers.has(all)).toBe(false);
    const overlap = new LedgerFill(seed, 3);
    overlap.append(fixture().page);
    overlap.append(fixture().page);
    overlap.append(page);
    overlap.commit(seed, all, true);
    expect(ledgers.has(all)).toBe(false);
    const legacy = new LedgerFill(seed, 3);
    legacy.append(page);
    legacy.commit(seed, all, true);
    expect(ledgers.has(all)).toBe(false);
    expect(() => new Ledger(seed).append(packets.get(fixture().page)!)).not.toThrow();
});

it("does not publish an initial partial page as complete", () => {
    const { page, all } = fixture();
    const initial = all.slice(0, 2);
    registerSeed(initial, packets.get(page)!);
    expect(ledgers.has(initial)).toBe(false);
});
