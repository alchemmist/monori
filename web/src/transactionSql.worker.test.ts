import { expect, it, vi } from "vitest";
import { tx } from "./test/render.jsx";

it("filters using actual in-memory SQLite, not the persistent cache", async () => {
    const scope = {
        postMessage: vi.fn<(value: unknown) => void>(),
        onmessage: vi.fn<(event: unknown) => void>(),
    };
    vi.stubGlobal("self", scope);
    try {
        const { default: init } = await import("@sqlite.org/sqlite-wasm");
        const sqlite = await init();
        const initialize = vi.fn(async () => sqlite);
        vi.doMock("@sqlite.org/sqlite-wasm", () => ({ default: initialize }));
        const {
            oo1: { DB },
            capi: c,
        } = sqlite;
        const prepare = vi.spyOn(DB.prototype, "prepare");
        const close = vi.spyOn(DB.prototype, "close");
        const register = c.sqlite3_set_authorizer.bind(c);
        const setPolicy = vi
            .spyOn(c, "sqlite3_set_authorizer")
            .mockImplementationOnce((...args) => {
                expect(prepare.mock.results[0]?.value).toHaveProperty("pointer", undefined);
                return register(...args);
            });
        const limit = vi.spyOn(c, "sqlite3_limit");
        const exec = vi.spyOn(DB.prototype, "exec");
        await import("./transactionSql.worker.js");
        const query = async (sql: string, currency = "EUR") => {
            const response = new Promise<unknown>((resolve) =>
                scope.postMessage.mockImplementationOnce(resolve),
            );
            scope.onmessage({
                data: {
                    sql,
                    rows: [
                        tx(1),
                        tx(2, {
                            accountId: 999,
                            amount: 500,
                            hidden: true,
                            categoryId: null,
                            transferId: "2",
                            card: "4321",
                            currency,
                            splits: [{ id: 1, categoryId: 2, amount: 500, comment: "" }],
                        }),
                    ],
                    accounts: new Map([[1, { name: "Wallet", currency: "USD" }]]),
                    categories: new Map([[2, "Food"]]),
                },
            });
            return response;
        };
        expect(
            await query(
                "SELECT * FROM transactions WHERE category='Food' AND abs(amount)=1000 AND account='Wallet' AND currency='USD' ",
            ),
        ).toEqual({ ids: new Set([1]) });
        expect(close).toHaveBeenCalledOnce();
        expect(exec).toHaveBeenCalledWith("PRAGMA query_only=ON");
        expect(limit.mock.calls.map((args) => args.slice(1))).toEqual([
            [c.SQLITE_LIMIT_LENGTH, 1000000],
            [c.SQLITE_LIMIT_COLUMN, 64],
        ]);
        const policy = setPolicy.mock.calls[0]![1];
        expect(policy(0, c.SQLITE_READ, "records", 0, 0, 0)).toEqual(c.SQLITE_DENY);
        expect(policy(0, c.SQLITE_UPDATE, "transactions", "amount", 0, 0)).toEqual(c.SQLITE_DENY);
        expect(await query("SELECT '1' AS id")).toEqual({
            error: "Expected integer transaction IDs.",
        });
        for (const name of [0 as const, "LoAd_Extension", "READFILE", "writefile"])
            expect(policy(0, c.SQLITE_FUNCTION, 0, name, 0, 0)).toBe(c.SQLITE_DENY);
        expect(
            await query(
                "SELECT id FROM transactions WHERE is_hidden UNION ALL SELECT id FROM transactions WHERE category IS NULL",
            ),
        ).toEqual({ ids: new Set([2]) });
        expect(await query("SELECT id FROM transactions WHERE 0")).toEqual({ ids: new Set() });
        expect(await query("SELECT SUM(amount)/100.0 AS total FROM transactions")).toEqual({
            columns: ["total"],
            rows: [["-5"]],
            truncated: false,
        });
        expect(
            await query(
                "SELECT category, SUM(amount) FROM transactions GROUP BY category ORDER BY category",
            ),
        ).toMatchObject({
            rows: [
                ["NULL", "500"],
                ["Food", "-1000"],
            ],
        });
        expect(
            await query(
                "WITH RECURSIVE n(i) AS (VALUES(0) UNION ALL SELECT i+1 FROM n WHERE i<300) SELECT i FROM n",
            ),
        ).toMatchObject({ truncated: true });
        expect(await query("SELECT zeroblob(4) AS data")).toMatchObject({ rows: [["[4 bytes]"]] });
        expect(
            await query(
                "SELECT account,currency,card,is_transfer,is_hidden,is_split FROM transactions ORDER BY id",
            ),
        ).toMatchObject({
            rows: [
                ["Wallet", "USD", "", "0", "0", "0"],
                ["", "EUR", "4321", "1", "1", "1"],
            ],
        });
        expect(await query("SELECT currency FROM transactions WHERE id=2", "")).toMatchObject({
            rows: [[""]],
        });
        expect(await query("SELECT printf('%0256d',0), printf('%0257d',0)")).toMatchObject({
            rows: [["0".repeat(256), "0".repeat(256) + "…"]],
        });
        for (const sql of [
            "SELECT id,id FROM transactions",
            "SELECT 42 AS id",
            "SELECT id FROM transactions; SELECT 1",
            "PRAGMA database_list",
            "DELETE FROM transactions",
            "SELECT * FROM sqlite_schema",
        ])
            expect(await query(sql)).toHaveProperty("error");
        initialize.mockRejectedValueOnce("WASM unavailable");
        expect(await query("SELECT 1")).toEqual({ error: "SQL failed" });
        initialize.mockRejectedValueOnce(new Error("SQLITE_AUTH"));
        expect(await query("SELECT 1")).toEqual({
            error: "Read-only: select from transactions only.",
        });
        setPolicy.mockReturnValueOnce(c.SQLITE_ERROR);
        expect(await query("SELECT 1")).toEqual({ error: "Cannot enable read-only mode." });
    } finally {
        vi.restoreAllMocks();
        vi.doUnmock("@sqlite.org/sqlite-wasm");
        vi.unstubAllGlobals();
    }
});
