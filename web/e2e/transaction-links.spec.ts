import { test, expect, openApp, gotoSection } from "./fixtures/fixtures.js";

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
    const copy = async () => {
        await page.getByRole("button", { name: "Copy transaction link" }).click();
        await expect(page.getByText(/Link to \d+ transactions? copied/)).toBeVisible();
        const url = await page.evaluate(() => navigator.clipboard.readText());
        expect(url).toMatch(/\/transactions\?selection=[\w-]+$/);
        await page.goto(url);
    };
    await boxes.first().check({ force: true });
    await boxes.nth(1).check({ force: true });
    await copy();
    await expect(boxes).toHaveCount(2);
    await expect(boxes.first()).not.toBeChecked();
    const reset = page.getByRole("link", { name: "Show all", exact: true });
    await reset.hover();
    await expect(page.getByText(/Only transactions from this link/)).toBeVisible();
    await reset.click();
    await expect(reset).toHaveCount(0);
    await expect(boxes).toHaveCount(3);
    await boxes.first().check({ force: true });
    await copy();
    await expect(page.locator("tr[data-transfer-focus]")).toHaveCount(1);
    await expect(boxes).toHaveCount(3);
});
