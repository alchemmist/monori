import { test } from "./fixtures/household.js";
import type { Page } from "@playwright/test";
import { expect, openApp, gotoSection } from "./fixtures/fixtures.js";

async function reopenSelection(page: Page) {
    await page.getByRole("button", { name: "Copy transaction link" }).click();
    await expect(page.getByText(/Link to \d+ transactions? copied/)).toBeVisible();
    const url = await page.evaluate(() => navigator.clipboard.readText());
    expect(url).toMatch(/\/transactions\?selection=[\w-]+$/);
    await page.goto(url);
}

test("private transaction links restore a selection or focus one row", async ({
    page,
    household,
    context,
}) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await openApp(page, household);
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
    await expect(page.locator(".tx-count")).toContainText("816 transactions");
    await expect(boxes.nth(2)).toBeVisible();
    await boxes.first().check({ force: true });
    await reopenSelection(page);
    await expect(page.locator("tr[data-transfer-focus]")).toHaveCount(1);
    await expect(page.locator(".tx-count")).toContainText("961 transactions");
    await expect(boxes.nth(2)).toBeVisible();
});

test("a linked transfer leg stays independent in a group and focused on its own", async ({
    page,
    household,
    context,
}) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const before = await household.snapshot();
    const withdrawal = before.transactions.find(
        (t) => t.date.startsWith("2026-06-01") && t.description === "ATM" && t.amount < 0,
    )!;
    const { outTxId, inTxId } = before.transfers.find((pair) => pair.outTxId === withdrawal.id)!;
    const purchase = household.ids["groceries.2026-06-15"];
    await openApp(page, household);
    await page.goto("/transactions?transfers=1");
    await page
        .locator(".tx-row_transfer")
        .filter({ hasText: "Wallet" })
        .first()
        .getByLabel("Show both transactions")
        .click();
    const leg = page.getByLabel(`Select transaction ${outTxId}`, { exact: true });
    await leg.check();
    await reopenSelection(page);
    await expect(page.locator("tr[data-transfer-focus]")).toHaveAttribute(
        "data-transaction-id",
        String(outTxId),
    );
    await leg.check();
    await page.getByLabel(`Select transaction ${purchase}`, { exact: true }).check();
    await reopenSelection(page);
    await expect(leg).not.toBeChecked();
    await page.getByLabel("Select all transactions", { exact: true }).check();
    await expect(page.getByLabel("Transaction summary")).toContainText("Selected 2");
    await expect(page.getByRole("button", { name: /Delete/ })).toHaveCount(0);
    await leg.uncheck();
    await page.getByRole("button", { name: "Delete transaction" }).click();
    await page.getByRole("button", { name: "Delete", exact: true }).click();
    await expect(page.getByText("Transaction deleted")).toBeVisible();
    const remaining = (await household.snapshot()).transactions.map((t) => t.id);
    expect(remaining).toContain(outTxId);
    expect(remaining).toContain(inTxId);
    expect(remaining).toEqual(before.transactions.map((t) => t.id).filter((id) => id !== purchase));
});
