import { test, expect } from "./fixtures/fixtures.js";

test("quick budget follows hover and keyboard focus but yields to manual entry", async ({
    page,
}) => {
    await page.goto("/demo/budget");
    const menu = page.getByRole("menu");
    const month = page.getByText("Month", { exact: true });
    const header = page.locator(".yg-msum").first();
    const trigger = header.locator(".quick-budget-cell");
    await expect(trigger).toHaveCSS("opacity", "0");
    await header.hover();
    await expect(trigger).toHaveCSS("opacity", "1");
    for (const selector of [".yg-row", ".cat-row"]) {
        if (selector === ".cat-row") await month.click();
        const row = page.locator(selector, { hasText: "Groceries" });
        const cell = row.locator(".budget-editable").first();
        const amount = cell.locator(".budget-cell");
        const action = cell.locator(".quick-budget-cell");
        const button = action.getByRole("button");
        await expect(action).toHaveCSS("opacity", "0");
        const box = await amount.boundingBox();
        await (selector === ".cat-row" ? row.locator("td").first() : cell).hover();
        await expect(action).toHaveCSS("opacity", "1");
        await button.hover();
        await button.click();
        await expect(menu).toBeVisible();
        await expect(menu).toHaveCSS("background-color", /^rgba\(/);
        await expect(menu).toHaveCSS("backdrop-filter", /^blur\(/);
        await page.mouse.move(0, 0);
        await expect(action).toHaveCSS("opacity", "1");
        await page.keyboard.press("Escape");
        await expect(menu).toBeHidden();
        await amount.focus();
        await page.keyboard.press("Tab");
        await expect(button).toBeFocused();
        await expect(action).toHaveCSS("opacity", "1");
        await page.keyboard.press("Enter");
        await expect(menu).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(menu).toBeHidden();
        await amount.click();
        const input = cell.locator("input");
        await expect(input).toBeFocused();
        await expect(action).toBeHidden();
        expect(await input.boundingBox()).toEqual(box);
        await page.keyboard.press("Escape");
        await expect(action).toHaveCSS("opacity", "1");
    }
});

test.describe("quick budget without hover", () => {
    test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } });
    test("a touch user can open a category menu without starting a manual edit", async ({
        page,
    }) => {
        await page.goto("/demo/budget");
        await page.getByText("Month", { exact: true }).tap();
        const row = page.locator(".cat-row", { hasText: "Groceries" });
        const action = row.locator(".quick-budget-cell");
        await expect(action).toHaveCSS("opacity", "1");
        await action.getByRole("button").tap();
        await expect(page.getByRole("menu")).toBeInViewport({ ratio: 1 });
        await expect(row.locator("input")).toHaveCount(0);
    });
});
