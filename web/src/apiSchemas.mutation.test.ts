import { beforeEach, expect, it, vi } from "vitest";
let schema: typeof import("./apiSchemas.js");
beforeEach(async () => {
    vi.resetModules();
    schema = await import("./apiSchemas.js");
});

const item = { i: "A-z:0_", x: 46.5, y: 100000, w: 1.5, h: 10000 };
it("permits distinct widgets up to the exact grid and item limits", () => {
    const items = Array.from({ length: 1000 }, (_, i) => ({ ...item, i: `widget:${i}` }));
    items[0] = { ...item, i: "A".repeat(128), x: 0, y: 0, w: 48 };
    const layout = { revision: 0, items };
    expect(schema.dashboardLayoutSchema.parse(layout)).toEqual(layout);
    expect(
        schema.dashboardLayoutSchema.safeParse({ ...layout, items: [...items, item] }).success,
    ).toBe(false);
    expect(
        schema.dashboardLayoutSchema.safeParse({ ...layout, items: [item, { ...item, y: 0 }] })
            .success,
    ).toBe(false);
});

it("rejects unsafe widget keys and out-of-bounds positions and sizes", () => {
    for (const patch of [
        { i: "" },
        { i: "a".repeat(129) },
        { i: "/a" },
        { i: "a/" },
        { i: "a b" },
        { i: "a.b" },
        { x: -0.5 },
        { x: 47 },
        { y: -1 },
        { y: 100001 },
        { w: 0.5 },
        { x: 0, w: 48.5 },
        { h: 10001 },
    ]) {
        expect(
            schema.dashboardLayoutSchema.safeParse({ revision: 2, items: [{ ...item, ...patch }] })
                .success,
            JSON.stringify(patch),
        ).toBe(false);
    }
});

it("defaults legacy accounts to on-budget and accepts only calendar months", async () => {
    const cash = {
        id: 1,
        name: "Cash",
        type: "cash",
        icon: "",
        color: "",
        iconImage: null,
        currency: "EUR",
        sort: 0,
        archived: false,
        openingBalance: -107,
        openingDate: null,
        connectionId: null,
        bankRef: "",
        cardTails: [],
    };
    expect(await schema.parseJson(Response.json(cash), schema.accountSchema)).toEqual({
        ...cash,
        offBudget: false,
    });
    const cell = { year: 2026, categoryId: 1, amount: 1234 };
    for (const month of [0, 1, 12, 13])
        expect(schema.budgetCellSchema.safeParse({ ...cell, month }).success).toBe(
            month === 1 || month === 12,
        );
});

it("requires nonempty bearer and transfer identifiers", async () => {
    await expect(
        schema.parseJson(
            Response.json({ access_token: "", token_type: "bearer" }),
            schema.authTokenSchema,
        ),
    ).rejects.toThrow();
    expect(schema.transferIdResponseSchema.safeParse({ transfer_id: "" }).success).toBe(false);
    const merged = [
        { id: "", out_tx_id: 1, in_tx_id: 2, amount: 500, days: 1, hint: true, mismatch: false },
    ];
    expect(schema.transferDetectionResponseSchema.safeParse({ merged, suggested: 0 }).success).toBe(
        false,
    );
});

it("maps transfer timestamps and both leg ids without leaking wire keys", () => {
    const base = { id: "move", origin: "manual", note: "rent" };
    expect(
        schema.transferSchema.parse({
            ...base,
            out_tx_id: 17,
            in_tx_id: 12,
            created_at: "2026-01-01",
        }),
    ).toEqual({ ...base, outTxId: 17, inTxId: 12, createdAt: "2026-01-01" });
});
