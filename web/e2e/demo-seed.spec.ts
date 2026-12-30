import { test, expect, openApp, gotoSection } from "./fixtures/fixtures.js";
import { demoSnapshot } from "../src/demo/demoData.js";

test("Add demo data seeds the whole demo dataset through the API", async ({ page, user }) => {
    const remote = test.info().project.use.baseURL?.startsWith("https://") === true;
    const seedTimeout = remote ? 300_000 : 15_000;
    test.setTimeout(remote ? 360_000 : 60_000);
    const before = await user.api.snapshot();
    expect(before.transactions.length, "user starts empty").toBe(0);

    await openApp(page, user);
    await gotoSection(page, "Settings");
    await page.getByRole("button", { name: "Add demo data" }).click();

    await expect(page.getByText("Demo data added")).toBeVisible({ timeout: seedTimeout });
    await expect(page.getByText("Could not add demo data")).toHaveCount(0);

    const after = await user.api.snapshot();
    const expectedTransferLegs = demoSnapshot.transactions.filter(
        (t) => t.transferId != null && t.transferId !== "",
    ).length;
    const seededTransferLegs = after.transactions.filter((t) => t.transferId != null).length;

    // Measured as deltas over the empty starting point (registration ships a
    // single default Cash account) and keyed to demoSnapshot itself, so growing
    // the demo keeps the test honest: whatever the dataset holds must seed.
    expect(after.accounts.length - before.accounts.length).toBe(demoSnapshot.accounts.length);
    expect(after.categories.length - before.categories.length).toBe(demoSnapshot.categories.length);
    expect(after.budgets.length - before.budgets.length).toBe(demoSnapshot.budgets.length);
    expect(after.transactions.length - before.transactions.length).toBe(
        demoSnapshot.transactions.length,
    );
    expect(seededTransferLegs, "transfer legs must be created").toBe(expectedTransferLegs);
    expect(after.transactions.filter((t) => t.refundOfId != null)).toHaveLength(3);
    expect(after.transactions.flatMap((t) => t.splits ?? [])).toHaveLength(2);
    expect(after.transactions.find((t) => t.description === "Lenta")?.date).toBe(
        "2026-05-05T10:00:00",
    );
    expect(after.transactions.find((t) => t.description.startsWith("Sasha's"))?.comment).toBe(
        "For Mum 🌷",
    );
    expect(after.categories.find((c) => c.name === "Bike payoff")?.goalStatus).toBe("achieved");
    expect(after.categories.find((c) => c.name === "Campus move")?.archived).toBe(true);
    expect(after.accounts.find((a) => a.name === "House deposit")?.offBudget).toBe(true);
    await page.getByRole("button", { name: "Add demo data" }).click();
    await expect(page.getByText("Demo data is already loaded")).toBeVisible({
        timeout: seedTimeout,
    });
    const replay = await user.api.snapshot();
    expect(replay.transactions).toEqual(after.transactions);
    expect(replay.budgets).toEqual(after.budgets);
});

test("demo authenticates independently and reads the real ledger", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("monori_token", "personal"));
    const calls: string[] = [];
    page.on("request", (request) => {
        const path = new URL(request.url()).pathname;
        if (path.startsWith("/api/")) {
            calls.push(path);
            expect(request.headers()["authorization"]).not.toBe("Bearer personal");
        }
    });
    await page.goto("/demo");
    const demo = page.getByRole("img", { name: /Demo mode/ });
    await demo.hover();
    await expect(page.getByRole("tooltip")).toContainText("Sample data as of 2026-06-15");
    await page.getByRole("button", { name: "Collapse sidebar" }).click();
    await expect(demo).toHaveText("D");
    await expect(page.getByRole("tooltip")).toHaveCount(0);
    await demo.hover();
    await expect(page.getByRole("tooltip")).toContainText("Demo mode");
    await expect(page.getByRole("tooltip")).toContainText("Sample data as of 2026-06-15");
    await expect(page.getByRole("tooltip")).toContainText("Edits last only for this session.");
    await expect(page.getByText("House deposit", { exact: true }).first()).toBeVisible();
    await page.goto("/demo/transactions");
    await expect(page.locator(".tx-count")).toContainText("816 transactions");
    await page.getByLabel("Search description or comment").fill("Green Market");
    await expect(page.getByText("Green Market", { exact: true }).first()).toBeVisible();
    expect(calls).toEqual(
        expect.arrayContaining([
            "/api/auth/demo",
            "/api/auth/me",
            "/api/snapshot",
            "/api/transactions",
        ]),
    );
    expect(await page.evaluate(() => localStorage.getItem("monori_token"))).toBe("personal");
});
