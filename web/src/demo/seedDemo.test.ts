import { describe, expect, it, vi } from "vitest";
import { seedDemoData } from "./seedDemo.js";
import { createDemoView, demoSnapshot } from "./demoData.js";

describe("demo snapshot", () => {
    it("isolates preview edits from the public artifact and persistent import", () => {
        const preview = createDemoView();
        const split = preview.transactions.find((t) => (t.splits?.length ?? 0) > 0)!;
        expect(split.splits!.map((p) => p.amount)).toEqual([-60001, -40000]);
        split.splits![0]!.amount = 0;
        expect(createDemoView()).toEqual(demoSnapshot);
        expect(preview).not.toEqual(demoSnapshot);
    });
    it("keeps three years of budgets and exact timestamps", () => {
        expect(demoSnapshot.budgets).toHaveLength(259);
        expect(
            demoSnapshot.transactions.filter((t) => t.source === "import").map((t) => t.date),
        ).toEqual(["2026-05-05T10:00:00", "2026-05-06T11:00:00"]);
        expect(demoSnapshot.transactions.some((t) => t.hidden === true)).toBe(false);
    });
    it("does not overdraw the cash account", () => {
        const cash = demoSnapshot.accounts.find((account) => account.type === "cash");
        if (!cash) throw new Error("demo cash account is missing");

        const balance =
            (cash.openingBalance ?? 0) +
            demoSnapshot.transactions
                .filter((transaction) => transaction.accountId === cash.id)
                .reduce((total, transaction) => total + transaction.amount, 0);

        expect(balance).toBeGreaterThanOrEqual(0);
    });
});

it("requests one atomic append, without submitting any financial data", async () => {
    const result = { imported: 817, skipped: 0, transfers: 72 };
    const request = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(result));
    await expect(seedDemoData()).resolves.toEqual(result);
    expect(request).toHaveBeenCalledOnce();
    expect(request).toHaveBeenCalledWith(
        "/api/demo-data",
        expect.objectContaining({ method: "POST" }),
    );
    expect(request.mock.calls[0]?.[1]?.body).toBeUndefined();
});
