import { test } from "./fixtures/household.js";
import { expect, openApp, gotoSection, reloadCurrentPage } from "./fixtures/fixtures.js";
import type { Page } from "@playwright/test";

// The kanban drag is custom pointer-event DnD with a 5px start threshold, so
// the mouse has to travel in real steps for the board to pick the drag up.
async function dragColumn(page: Page, fromGid: number, toGid: number) {
    const from = page.locator(`.kb-col[data-gid="${fromGid}"] .kb-col__head`);
    const to = page.locator(`.kb-col[data-gid="${toGid}"] .kb-col__head`);
    const a = await from.boundingBox();
    const b = await to.boundingBox();
    const startX = a!.x + a!.width / 2;
    const startY = a!.y + a!.height / 2;
    const endX = b!.x + 8;
    const endY = b!.y + b!.height / 2;
    await page.mouse.move(startX, startY);
    await page.mouse.down();
    for (let i = 1; i <= 12; i++) {
        await page.mouse.move(
            startX + ((endX - startX) * i) / 12,
            startY + ((endY - startY) * i) / 12,
        );
    }
    await page.mouse.up();
}

test("reordering a group on the kanban carries into the budget grid", async ({
    page,
    household,
}) => {
    const groups = (await household.snapshot()).groups;
    const first = groups.find((g) => g.name === "Home")!.id;
    const second = groups.find((g) => g.name === "Daily")!.id;
    await openApp(page, household);
    await gotoSection(page, "Categories");
    await expect(page.locator(`.kb-col[data-gid="${first}"]`)).toBeVisible();

    const order = async () =>
        (
            await page
                .locator(".kb-col[data-gid]")
                .evaluateAll((els) => els.map((e) => e.dataset["gid"]))
        )
            .map(Number)
            .filter((id) => id === first || id === second);
    await expect.poll(order).toEqual([first, second]);
    await dragColumn(page, second, first);
    await expect.poll(order).toEqual([second, first]);

    // the new order survives a reload (persisted through the reorder API) ...
    await reloadCurrentPage(page);
    await expect(page.locator(".sidebar")).toBeVisible();
    await gotoSection(page, "Categories");
    await expect.poll(order).toEqual([second, first]);

    // ... and the budget grid lists the groups in the same kanban order
    await gotoSection(page, "Budget");
    const rows = page.locator(".yg-group", { hasText: /Home|Daily/ });
    await expect(rows.first()).toContainText("Daily");
    await expect(rows.nth(1)).toContainText("Home");
    // Creation order remains Home then Daily; the picker must follow the drag.
    await gotoSection(page, "Transactions");
    await page
        .locator(`[data-transaction-id="${household.ids["groceries.2026-06-15"]}"]`)
        .locator(".gsel")
        .last()
        .click();
    const labels = page.locator(".gsel__drop .gsel__grp").filter({ hasText: /^(Home|Daily)$/ });
    await expect(labels).toHaveText(["Daily", "Home"]);
});
