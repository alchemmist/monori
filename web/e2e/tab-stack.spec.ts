import { test, expect } from "@playwright/test";

test("seven split cards stay joined while the middle card slides in both directions", async ({
    page,
}) => {
    await page.goto("/demo/transactions");
    const rows = page.locator("tbody input[type=checkbox]");
    for (let i = 0; i < 7; i++) await rows.nth(i).check();
    await page.getByRole("button", { name: "Split transactions" }).click();
    const cards = page.locator(".ui-tab");
    await expect(cards).toHaveCount(7);
    await cards.evaluateAll(async (nodes) => {
        await Promise.all(nodes.flatMap((node) => node.getAnimations().map((a) => a.finished)));
    });
    // Leave room for two expanded cards so every strip is on screen.
    const grip = cards.first().getByRole("separator");
    const box = (await grip.boundingBox())!;
    await grip.hover();
    await page.mouse.down();
    await page.mouse.move(box.x + 300, box.y + box.height / 2, { steps: 5 });
    await page.mouse.up();
    await expect.poll(async () => (await grip.boundingBox())!.x).toBeGreaterThan(box.x + 275);
    const parked = page.locator(".ui-tab_collapsed:not(.ui-tab_animating)");
    const checkStrips = async () => {
        await expect(parked).toHaveCount(6);
        expect(
            await parked.evaluateAll((nodes) =>
                nodes.every(
                    (node) =>
                        node.clientWidth === node.querySelector(".ui-tab__strip")!.clientWidth + 1,
                ),
            ),
        ).toBe(true);
    };
    await checkStrips();
    for (const action of ["Expand", "Collapse"]) {
        const middle = cards.nth(3);
        const button = middle.getByRole("button", { name: new RegExp(`^${action}`) });
        const result = await button.evaluate(async (target) => {
            const cards = Array.from(document.querySelectorAll<HTMLElement>(".ui-tab"));
            const positions = () => cards.map((card) => card.getBoundingClientRect().left);
            const start = positions();
            (target as HTMLButtonElement).click();
            let error = 0;
            let current = start;
            const until = performance.now() + 350;
            do {
                await new Promise(requestAnimationFrame);
                current = positions();
                const delta = current[3]! - start[3]!;
                current.forEach((left, i) => {
                    error = Math.max(error, Math.abs(left - start[i]! - (i < 3 ? 0 : delta)));
                });
            } while (performance.now() < until);
            return { error, travel: current[3]! - start[3]! };
        });
        expect(result.error).toBeLessThan(1);
        expect(action === "Expand" ? -result.travel : result.travel).toBeGreaterThan(100);
    }
    await checkStrips();
});

test("split controls fit as the middle of three expanded tabs narrows", async ({ page }) => {
    await page.goto("/demo/transactions");
    const rows = page.locator("tbody input[type=checkbox]");
    for (let i = 0; i < 3; i++) await rows.nth(i).check();
    await page.getByRole("button", { name: "Split transactions" }).click();
    const cards = page.locator(".ui-tab");
    await expect(cards).toHaveCount(3);
    await cards.evaluateAll((nodes) => {
        for (const card of nodes) {
            if (card.classList.contains("ui-tab_collapsed"))
                card.querySelector<HTMLElement>(".ui-tab__strip")?.click();
        }
    });
    await expect(page.locator(".ui-tab:not(.ui-tab_collapsed, .ui-tab_animating)")).toHaveCount(3);
    await cards.evaluateAll((nodes) => {
        for (const card of nodes) (card as HTMLElement).style.setProperty("--ui-tab-w", "380px");
    });
    const middle = cards.nth(1);
    const content = middle.locator(".ui-tab__content");
    await expect(content.getByRole("button", { name: "Remove part 1" })).toBeVisible();
    for (const width of [600, 480, 380, 300, 240, 160]) {
        await middle.evaluate((card, w) => card.style.setProperty("--ui-tab-w", `${w}px`), width);
        expect(await content.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
    }
});

test("a narrow add tab keeps its title, controls and footer in view", async ({ page }) => {
    await page.goto("/demo/transactions");
    await page.getByRole("button", { name: "Add transaction" }).click();
    const tab = page.locator(".ui-tab");
    await tab.evaluate((card) => card.style.setProperty("--ui-tab-w", "160px"));
    for (const selector of [
        ".ui-tab__title",
        ".ui-tab__content",
        "[role=radiogroup]",
        ".ui-tab__footer",
    ]) {
        await expect
            .poll(() => tab.locator(selector).evaluate((el) => el.scrollWidth - el.clientWidth))
            .toBe(0);
    }
    await tab.getByText("Income", { exact: true }).click();
    await expect(tab.getByRole("radio", { name: "Income" })).toBeChecked();
});
