import { expect, it, vi } from "vitest";
import { tx } from "./test/render.jsx";

it("filters using actual in-memory SQLite, not the persistent cache", async () => {
    const scope = {
        postMessage: vi.fn<(value: unknown) => void>(),
        onmessage: vi.fn<(event: unknown) => void>(),
    };
    vi.stubGlobal("self", scope);
    try {
        await import("./transactionSql.worker.js");
        const query = async (sql: string) => {
            const response = new Promise<unknown>((resolve) =>
                scope.postMessage.mockImplementationOnce(resolve),
            );
            scope.onmessage({
                data: {
                    sql,
                    rows: [tx(1), tx(2, { amount: 500, hidden: true, categoryId: null })],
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
        for (const sql of [
            "SELECT id,id FROM transactions",
            "SELECT 42 AS id",
            "SELECT id FROM transactions; SELECT 1",
            "PRAGMA database_list",
            "DELETE FROM transactions",
            "SELECT * FROM sqlite_schema",
        ])
            expect(await query(sql)).toHaveProperty("error");
    } finally {
        vi.unstubAllGlobals();
    }
});
