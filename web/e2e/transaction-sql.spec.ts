import { expect, test } from "@playwright/test";

test("SQL matches intersect ledger filters and survive an invalid draft", async ({ page }) => {
    await page.goto("/demo/transactions");
    const rows = page.locator(".tx-grid .cat-row");
    await expect(rows.first()).toBeVisible();
    await page.getByRole("button", { name: "Add filter" }).click();
    await page.getByRole("menuitem", { name: "SQL", exact: true }).click();
    const editor = page.getByLabel("SQL filter query");
    const run = async (sql: string) => {
        await editor.fill(sql);
        await editor.press("Control+Enter");
    };
    await run("SELECT * FROM transactions WHERE NOT is_hidden AND NOT is_transfer LIMIT 3");
    await expect(rows).toHaveCount(3);
    await run("DELETE FROM transactions");
    await expect(page.getByText("Read-only: select from transactions only.")).toBeVisible();
    await expect(rows).toHaveCount(3);
    await run("SELECT SUM(amount)/100.0 AS total FROM transactions");
    const table = page.getByRole("table", { name: "SQL results" });
    await expect(table.getByText("total")).toBeVisible();
    await expect(table.locator("td")).toHaveText(/^-?\d/);
    await expect(rows).toHaveCount(3);
    await run("WITH t AS (SELECT id FROM transactions) SELECT id FROM t WHERE 0");
    await expect(page.getByText(/Active filter · 0 matches/)).toBeVisible();
    await expect(rows).toHaveCount(0);
    await page.getByRole("button", { name: "Top 10 expenses" }).click();
    await page.getByRole("button", { name: "Run SQL" }).click();
    await expect(page.getByText(/Active filter · 10 matches/)).toBeVisible();
    const search = page.getByLabel("Search description or comment");
    await search.fill("no-matching-description-in-demo");
    await expect(rows).toHaveCount(0);
    await page.getByLabel("Remove SQL filter").click();
    await expect(rows).toHaveCount(0);
    await search.fill("");
    await expect(rows.first()).toBeVisible();
});
