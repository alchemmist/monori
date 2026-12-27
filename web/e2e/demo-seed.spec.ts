import { test, expect, openApp, gotoSection } from "./fixtures/fixtures.js";
import { demoSnapshot } from "../src/demo/demoData.js";

// The "Add demo data" button replays the bundled demo dataset into the signed-in
// account through the regular API (web/src/demo/seedDemo.js). Because it rides on
// the real endpoints, it silently rots whenever an API contract shifts under it —
// a past bug dropped every transaction and transfer while still creating accounts,
// categories and budgets. This test drives the actual button and checks the whole
// dataset lands, so any future drift shows up as a red test instead of an empty
// ledger nobody notices.
test("Add demo data seeds the whole demo dataset through the API", async ({ page, user }) => {
    const remote = test.info().project.use.baseURL?.startsWith("https://") === true;
    const seedTimeout = remote ? 300_000 : 15_000;
    test.setTimeout(remote ? 360_000 : 60_000);
    const before = await user.api.snapshot();
    expect(before.transactions.length, "user starts empty").toBe(0);

    await openApp(page, user);
    await gotoSection(page, "Settings");
    await page.getByRole("button", { name: "Add demo data" }).click();

    // The full seed makes sequential API calls that can exceed 5s under parallel load.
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

test("public demo loads the published ledger without any account requests", async ({ page }) => {
    const calls: string[] = [];
    await page.route("**/api/**", async (route) => {
        calls.push(route.request().url());
        await route.abort();
    });
    await page.goto("/demo/budget");
    await expect(page.getByText(/Sample data as of 2026-06-15/)).toBeVisible();
    await expect(page.getByText("House deposit", { exact: true }).first()).toBeVisible();
    await page.goto("/demo/transactions");
    await expect(page.getByText("Green Market", { exact: true }).first()).toBeVisible();
    expect(calls).toEqual([]);
});
