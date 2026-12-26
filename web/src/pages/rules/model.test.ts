import { expect, it, vi } from "vitest";
import * as rules from "./model.js";
it("round trips rule trees, activity and explicit confirmations through the authenticated API", async () => {
    const doc: rules.Document = { version: 1, revision: 1, rules: [rules.newRule(2, "Tea")] };
    const fetch = vi.spyOn(globalThis, "fetch");
    const respond = (value: unknown) => fetch.mockResolvedValueOnce(Response.json(value));
    respond(doc);
    expect(await rules.read()).toEqual(doc);
    respond(doc);
    expect(await rules.save(doc)).toEqual(doc);
    respond(doc);
    expect(await rules.convert(1, [[2, ["tea"]]])).toEqual(doc);
    respond([]);
    expect(await rules.activity()).toEqual([]);
    respond({ updated: 1 });
    expect(await rules.apply("token", [2])).toEqual({ updated: 1 });
    respond({ updated: 1 });
    expect(await rules.undo(7)).toEqual({ updated: 1 });
    expect(fetch.mock.calls.map((c) => c[0])).toEqual([
        "/api/rules",
        "/api/rules",
        "/api/rules/convert",
        "/api/rules/activity",
        "/api/rules/apply",
        "/api/rules/activity/7/undo",
    ]);
    fetch.mockRestore();
});
it("restricts the preview to pending rows only when requested", async () => {
    const doc: rules.Document = { version: 1, revision: 1, rules: [rules.newRule(2, "Tea")] };
    const preview = { token: "preview", rows: [] };
    const fetch = vi
        .spyOn(globalThis, "fetch")
        .mockImplementation(async () => Response.json(preview));
    try {
        expect(await rules.preview(doc)).toEqual(preview);
        expect(await rules.preview(doc, "pending")).toEqual(preview);
        expect(await rules.preview(doc, "all")).toEqual(preview);
        expect(fetch.mock.calls.map(([url]) => url)).toEqual([
            "/api/rules/preview",
            "/api/rules/preview?pending=true",
            "/api/rules/preview",
        ]);
        for (const [, init] of fetch.mock.calls) {
            expect(init).toMatchObject({ method: "POST", body: JSON.stringify(doc) });
        }
    } finally {
        fetch.mockRestore();
    }
});
it("rejects negative values and incomplete nested bounds", () => {
    for (const value of ["-2", "", "bad", "2"])
        expect(
            rules.complete(
                rules.amounts(
                    {
                        mode: "all",
                        nodes: [
                            { mode: "any", nodes: [{ field: "amount", op: "between", value }] },
                        ],
                    },
                    true,
                ),
            ),
        ).toBe(false);
});
it("encodes a scalar amount without a stale upper bound and accepts complete nested groups", () => {
    const group: rules.Group = {
        mode: "any",
        nodes: [{ field: "amount", op: "above", value: "10", end: "11" }],
    };
    const encoded = rules.amounts(group, true);
    expect(encoded.nodes[0]).toMatchObject({ value: "1000", end: "" });
    expect(rules.complete({ mode: "all", nodes: [encoded] })).toBe(true);
});
it("requires a four digit year", () => {
    for (const value of ["2", "0000", "2026"])
        expect(rules.complete({ mode: "all", nodes: [{ field: "date", op: "year", value }] })).toBe(
            value === "2026",
        );
});
it("checks numeric magnitudes and calendar bounds before preview", () => {
    for (const [field, value, end] of [
        ["amount", "bad", "10"],
        ["amount", "100", "99"],
        ["date", "2026-03-01", "2026-01-01"],
    ] as const) {
        expect(rules.complete({ mode: "all", nodes: [{ field, op: "between", value, end }] })).toBe(
            false,
        );
    }
    expect(
        rules.complete({
            mode: "all",
            nodes: [{ field: "amount", op: "between", value: "99", end: "100" }],
        }),
    ).toBe(true);
});
it("keeps legacy blank account currencies visible without inventing a denomination", async () => {
    const tx = {
        amount: -105,
        currency: "",
        account_id: 1,
        category_id: null,
        description: "Tea",
        date: "2026-01-01",
    };
    const row = { id: 1, category: 2, hits: [], pending: true, comment: "", tx };
    const fetch = vi
        .spyOn(globalThis, "fetch")
        .mockResolvedValueOnce(Response.json({ token: "preview", rows: [row] }));
    try {
        expect((await rules.preview({ version: 1, revision: 0, rules: [] })).rows[0]?.tx).toEqual(
            tx,
        );
        expect(rules.previewAmount(tx.amount, tx.currency)).toContain("(unknown currency)");
    } finally {
        fetch.mockRestore();
    }
});
