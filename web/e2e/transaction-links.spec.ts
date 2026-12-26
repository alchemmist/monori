import type { Page } from "@playwright/test";
import { test, expect, openApp, gotoSection } from "./fixtures/fixtures.js";

async function reopenSelection(page: Page) {
    await page.getByRole("button", { name: "Copy transaction link" }).click();
    await expect(page.getByText(/Link to \d+ transactions? copied/)).toBeVisible();
    const url = await page.evaluate(() => navigator.clipboard.readText());
    expect(url).toMatch(/\/transactions\?selection=[\w-]+$/);
    await page.goto(url);
}

test("private transaction links restore a selection or focus one row", async ({
    page,
    user,
    context,
}) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const accountId = (await user.api.snapshot()).accounts[0]!.id;
    for (const description of ["One", "Two", "Three"]) {
        await user.api.addTransaction({ accountId, amount: -12345, description });
    }
    await openApp(page, user);
    await gotoSection(page, "Transactions");
    const boxes = page.locator("tr[data-transaction-id] input[type=checkbox]");
    await boxes.first().check({ force: true });
    await boxes.nth(1).check({ force: true });
    await reopenSelection(page);
    await expect(boxes).toHaveCount(2);
    await expect(boxes.first()).not.toBeChecked();
    const reset = page.getByRole("link", { name: "Show all", exact: true });
    await reset.hover();
    await expect(page.getByText(/Only transactions from this link/)).toBeVisible();
    await reset.click();
    await expect(reset).toHaveCount(0);
    await expect(boxes).toHaveCount(3);
    await boxes.first().check({ force: true });
    await reopenSelection(page);
    await expect(page.locator("tr[data-transfer-focus]")).toHaveCount(1);
    await expect(boxes).toHaveCount(3);
});

test("a linked transfer leg stays independent in a group and focused on its own", async ({
    page,
    user,
    context,
    request,
}) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const accountId = (await user.api.snapshot()).accounts[0]!.id;
    const savings = await user.api.createAccount({ name: "Savings" });
    const purchase = await user.api.addTransaction({
        accountId,
        amount: -100,
        description: "Coffee",
    });
    const transfer = await request.post("/api/transfers", {
        headers: { authorization: `Bearer ${user.token}` },
        data: {
            fromAccountId: accountId,
            toAccountId: savings.id,
            amount: 300,
            date: "2026-06-10",
        },
    });
    expect(transfer.ok()).toBeTruthy();
    const { outTxId, inTxId } = (await user.api.snapshot()).transfers[0]!;
    await openApp(page, user);
    await page.goto("/transactions?transfers=1");
    await page.getByLabel("Show both transactions").click();
    const leg = page.getByLabel(`Select transaction ${outTxId}`, { exact: true });
    await leg.check();
    await reopenSelection(page);
    await expect(page.locator("tr[data-transfer-focus]")).toHaveAttribute(
        "data-transaction-id",
        String(outTxId),
    );
    await leg.check();
    await page.getByLabel(`Select transaction ${purchase.id}`, { exact: true }).check();
    await reopenSelection(page);
    await expect(leg).not.toBeChecked();
    await page.getByLabel("Select all transactions", { exact: true }).check();
    await expect(page.getByLabel("Transaction summary")).toContainText("Selected 2");
    await expect(page.getByRole("button", { name: /Delete/ })).toHaveCount(0);
    await leg.uncheck();
    await page.getByRole("button", { name: "Delete transaction" }).click();
    await page.getByRole("button", { name: "Delete", exact: true }).click();
    await expect(page.getByText("Transaction deleted")).toBeVisible();
    const remaining = (await user.api.snapshot()).transactions.map((t) => t.id);
    expect(new Set(remaining)).toEqual(new Set([outTxId, inTxId]));
});
