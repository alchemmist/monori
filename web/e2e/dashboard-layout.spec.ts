import { expect, test, type Locator, type Page } from "@playwright/test";

async function drag(page: Page, handle: Locator, dx: number, dy: number) {
    await handle.scrollIntoViewIfNeeded();
    await handle.hover();
    const box = await handle.boundingBox();
    if (!box) throw new Error("Missing layout handle");
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + dx, box.y + box.height / 2 + dy, { steps: 12 });
    await page.mouse.up();
}

test("dashboard saves both sections, cancels and resets without losing cards", async ({ page }) => {
    await page.goto("/demo/dashboard");
    const edit = page.getByRole("button", { name: "Edit layout" });
    const main = page.locator(".react-grid-layout").first();
    const annual = page.locator(".dash-section .react-grid-layout");
    const card = main.locator(".balance-card").first();
    const metric = annual.locator(".kpi").first();
    const width = () => card.evaluate((el) => el.clientWidth);
    const left = () => metric.evaluate((el) => el.getBoundingClientRect().left);
    await expect(edit).toBeVisible();
    const count = await page.locator(".dash-grid-card").count();
    const initial = await width();
    const origin = await left();
    await edit.click();
    await drag(page, main.locator(".react-resizable-handle-se").first(), -120, 0);
    await expect.poll(width).toBeLessThan(initial - 80);
    await drag(page, annual.locator(".dash-grid-grip").first(), 320, 0);
    await expect.poll(left).toBeGreaterThan(origin + 200);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await page.reload();
    await expect(edit).toBeVisible();
    await expect.poll(width).toBeLessThan(initial - 80);
    await expect.poll(left).toBeGreaterThan(origin + 200);
    await edit.click();
    await page.getByText("Reset layout").click();
    await expect.poll(width).toBe(initial);
    await page.getByText("Cancel", { exact: true }).click();
    await expect.poll(width).toBeLessThan(initial - 80);
    await edit.click();
    await page.getByText("Reset layout").click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(width).toBe(initial);
    await expect.poll(left).toBe(origin);
    await expect(page.locator(".dash-grid-card")).toHaveCount(count);
    await expect(page.locator(".dash-grid-grip")).toHaveCount(0);
});
