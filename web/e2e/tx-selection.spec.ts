import { test, expect } from "@playwright/test";

for (const modifier of ["Control", "Meta"] as const) {
    test(`${modifier} selects rows instead of editing and drags in table order`, async ({
        page,
    }) => {
        await page.goto("/demo/transactions");
        const boxes = page.locator(".tx-grid tbody input[type=checkbox]");
        const descriptions = page.locator(".tx-grid tbody .tx-description");
        const checked = page.locator(".tx-grid tbody input:checked");
        await descriptions.nth(1).click({ modifiers: [modifier] });
        await expect(boxes.nth(1)).toBeChecked();
        await expect(page.locator(".tx-edit__input")).toHaveCount(0);

        await page.keyboard.down(modifier);
        await descriptions.nth(6).hover();
        await page.mouse.down();
        await descriptions.nth(2).hover();
        await expect(checked).toHaveCount(6);
        await descriptions.nth(4).hover();
        await page.mouse.up();
        await page.keyboard.up(modifier);
        await expect(checked).toHaveCount(4);
        for (const index of [1, 4, 5, 6]) await expect(boxes.nth(index)).toBeChecked();

        await boxes.nth(4).hover();
        await page.mouse.down();
        await boxes.nth(6).hover();
        await page.mouse.up();
        await expect(checked).toHaveCount(1);
        await expect(boxes.nth(1)).toBeChecked();
        await descriptions.nth(1).click();
        await expect(page.locator(".tx-edit__input")).toBeVisible();
    });
}

test("checkbox drag continues after the first row scrolls out of the virtual window", async ({
    page,
}) => {
    await page.goto("/demo/transactions");
    const boxes = page.locator(".tx-grid tbody input[type=checkbox]");
    const first = boxes.first();
    await first.hover();
    const name = await first.getAttribute("aria-label");
    const box = (await first.boundingBox())!;
    await page.mouse.down();
    await boxes.nth(4).hover();
    await expect(page.locator(".tx-grid tbody input:checked")).toHaveCount(5);
    await page.mouse.move(box.x + box.width / 2, page.viewportSize()!.height - 5);
    await expect(page.getByLabel(name!, { exact: true })).toHaveCount(0);
    await page.mouse.up();
    await expect(boxes.first()).toBeChecked();
    await page.evaluate(() => window.scrollTo(0, 0));
    await expect(page.getByLabel(name!, { exact: true })).toBeChecked();
});
