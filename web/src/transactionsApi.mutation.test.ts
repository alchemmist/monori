import { afterEach, beforeEach, expect, it, vi } from "vitest";

const request = vi.fn<typeof fetch>();
let api: typeof import("./transactionsApi.js").transactionsApi;
beforeEach(async () => {
    vi.resetModules();
    api = (await import("./transactionsApi.js")).transactionsApi;
    vi.stubGlobal("fetch", request.mockReset());
});
afterEach(() => vi.unstubAllGlobals());

it("keeps split ids, optimistic versions and affected counts distinct on hidden edits", async () => {
    const part = { categoryId: 3, amount: -975, comment: "Fare" };
    const saved = { splits: [{ ...part, id: 1, uid: "line" }] };
    request
        .mockResolvedValueOnce(Response.json({ total: 1100, rows: [] }))
        .mockResolvedValueOnce(Response.json({ ok: true }))
        .mockResolvedValueOnce(Response.json(saved))
        .mockResolvedValueOnce(Response.json({ affected: 1 }))
        .mockResolvedValueOnce(Response.json({ ok: true }));
    expect(await api.hiddenTx(1000)).toEqual({ total: 1100, rows: [] });
    expect(request.mock.calls[0]?.[0]).toBe("/api/transactions?hidden=true&limit=1000&offset=1000");
    expect(await api.patchTx(4, { categoryId: null })).toEqual({ ok: true });
    expect(await api.replaceTxSplits(4, [part])).toEqual(saved);
    expect(await api.bulkTransactions("unhide", [4, 6], ["v2", null])).toEqual({ affected: 1 });
    expect(request.mock.calls[3]?.[1]?.body).toBe(
        '{"action":"unhide","ids":[4,6],"expected":["v2",null]}',
    );
    expect(await api.deleteTx(6)).toEqual({ ok: true });
});

it("normalizes transfer suggestions and retains merged ids in server order", async () => {
    const details = { amount: 2575, days: 2, hint: true, mismatch: false };
    const candidate = { ...details, out_tx_id: 11, in_tx_id: 15 };
    const pair = { outTxId: 11, inTxId: 15 };
    request
        .mockResolvedValueOnce(Response.json({ rows: [candidate], transactions: [] }))
        .mockResolvedValueOnce(Response.json({ ok: true }))
        .mockResolvedValueOnce(
            Response.json({
                merged: [
                    { ...candidate, id: "tx-b" },
                    { ...candidate, out_tx_id: 12, in_tx_id: 13, id: "tx-a" },
                ],
                suggested: 3,
            }),
        );
    expect(await api.transferSuggestions()).toEqual({
        rows: [{ ...details, ...pair }],
        transactions: [],
    });
    expect(await api.dismissTransferSuggestion(pair)).toEqual({ ok: true });
    expect(await api.detectTransfers()).toEqual({ merged: ["tx-b", "tx-a"], suggested: 3 });
    expect(request.mock.calls[0]?.[0]).toBe("/api/transfers/suggestions?reviewAccounts=true");
});

it("returns the persisted transfer identity for new and linked legs", async () => {
    request
        .mockResolvedValueOnce(Response.json({ transfer_id: "first" }))
        .mockResolvedValueOnce(Response.json({ ok: true }))
        .mockResolvedValueOnce(Response.json({ transfer_id: "second" }));
    expect(
        await api.createTransfer({
            fromAccountId: 3,
            toAccountId: 7,
            date: "2026-01-01",
            amount: 1001,
        }),
    ).toEqual({ transferId: "first" });
    expect(await api.splitTransfer("first")).toEqual({ ok: true });
    expect(await api.linkTransfer({ outTxId: 10, inTxId: 11 })).toEqual({ transferId: "second" });
    expect(request.mock.calls[1]?.[0]).toBe("/api/transfers/first");
});
