import type { Locator, Page } from "@playwright/test";
import { parseJson, userSchema, dashboardLayoutSchema } from "../src/apiSchemas.js";
import { expect, gotoSection, openApp, test } from "./fixtures/fixtures.js";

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
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    await expectGridWidth(main);
    const count = await page.locator(".dash-grid-card").count();
    const initial = await width();
    const origin = await left();
    await edit.click();
    await drag(page, main.locator(".react-resizable-handle-se").first(), -120, 0);
    await expect.poll(width).toBeLessThan(initial - 80);
    await drag(page, annual.locator(".dash-grid-grip").first(), 320, 0);
    await expect.poll(left).toBeGreaterThan(origin + 200);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(edit).toBeVisible();
    await page.reload();
    await expect(edit).toBeVisible();
    await expect.poll(width).toBeLessThan(initial - 80);
    await expect.poll(left).toBeGreaterThan(origin + 200);
    await edit.click();
    await page.getByText("Reset layout").click();
    await page.getByRole("button", { name: "Yes, reset" }).click();
    await expect.poll(width).toBe(initial);
    const resetLeft = await left();
    await page.getByText("Cancel", { exact: true }).click();
    await expect.poll(width).toBeLessThan(initial - 80);
    await edit.click();
    await page.getByText("Reset layout").click();
    await page.getByRole("button", { name: "Yes, reset" }).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(width).toBe(initial);
    await expect.poll(left).toBe(resetLeft);
    await expect(page.locator(".dash-grid-card")).toHaveCount(count);
    await expect(page.locator(".dash-grid-grip")).toHaveCount(0);
});

test("new cards clear saved positions and preserve the original browser layout", async ({
    page,
    user,
    request,
}) => {
    const { id } = await parseJson(
        await request.get("/api/auth/me", { headers: { Authorization: `Bearer ${user.token}` } }),
        userSchema,
    );
    const key = `monori.dashboard.layout.v1.${id}`;
    const saved = JSON.stringify([
        { i: "metric:net", x: 0, y: 0, w: 48, h: 2 },
        { i: "removed", x: 0, y: 2, w: 12, h: 2 },
    ]);
    await openApp(page, user);
    await page.evaluate(([key, value]) => localStorage.setItem(key, value), [key, saved] as const);
    await gotoSection(page, "Dashboard");
    const edit = page.getByRole("button", { name: "Edit layout" });
    await expect(edit).toBeVisible();
    const main = page.locator(".react-grid-layout").first();
    await expect(main.locator(".balance-card").first()).toBeVisible();
    await expect
        .poll(() =>
            main.locator(".dash-grid-card").evaluateAll((cards) => {
                const boxes = cards.map((card) => card.getBoundingClientRect());
                return boxes.some((a, i) =>
                    boxes
                        .slice(i + 1)
                        .some(
                            (b) =>
                                a.left < b.right &&
                                a.right > b.left &&
                                a.top < b.bottom &&
                                a.bottom > b.top,
                        ),
                );
            }),
        )
        .toBe(false);
    expect(await page.evaluate((key) => localStorage.getItem(key), key)).toBe(saved);
});

test("narrow demo views preserve the selected range and pending layout", async ({ page }) => {
    await page.goto("/demo/dashboard");
    const edit = page.getByRole("button", { name: "Edit layout" });
    await expect(edit).toBeVisible();
    const preset = page.locator(".preset-row").getByRole("button", { name: "1y", exact: true });
    await preset.click();
    await edit.click();
    await page.getByText("Reset layout").click();
    await page.getByRole("button", { name: "Yes, reset" }).click();
    for (const width of [640, 390]) {
        await page.setViewportSize({ width, height: 844 });
        await expect(page.locator(".balance-row")).toBeVisible();
        await expect(preset).toHaveAttribute("data-selected", "true");
        await expect(edit).toHaveCount(0);
        await expect(page.getByRole("heading", { name: /Yearly analytics/ })).toBeVisible();
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await expect(preset).toHaveAttribute("data-selected", "true");
    await page.getByText("Cancel", { exact: true }).click();
    await expect(edit).toBeVisible();
});

async function expectGridWidth(grid: Locator) {
    await expect
        .poll(() =>
            grid.evaluate((el) => {
                const full = el.querySelector<HTMLElement>(".dash-grid-card:last-child")!;
                return Math.abs(full.offsetWidth - el.clientWidth);
            }),
        )
        .toBeLessThan(2);
}

test("window resizing never rewrites an edited dashboard", async ({ page }) => {
    await page.goto("/demo/dashboard");
    const edit = page.getByRole("button", { name: "Edit layout" });
    const save = page.getByRole("button", { name: "Save", exact: true });
    const saved = async () => {
        const response = page.waitForResponse(
            (r) => r.url().includes("/api/dashboard/layout") && r.request().method() === "PUT",
        );
        await save.click();
        const result = await response;
        expect(result.ok()).toBe(true);
        return dashboardLayoutSchema.parse(await result.json()).items;
    };
    await edit.click();
    await drag(page, page.locator(".react-resizable-handle-se").first(), -125, 70);
    const initial = await saved();
    expect(initial).not.toBeNull();
    await edit.click();
    const grid = page.locator(".react-grid-layout").first();
    const geometry = () =>
        page
            .locator(".dash-grid-card")
            .evaluateAll((cards) => cards.map((card) => card.getAttribute("style")));
    const before = await geometry();
    for (const width of [1050, 1300, 960, 1800, 1600]) {
        await page.setViewportSize({ width, height: 900 });
        await expectGridWidth(grid);
    }
    await expect.poll(geometry).toEqual(before);
    expect(await saved()).toEqual(initial);
});

test("dragging against the right edge keeps the widget inside the grid", async ({ page }) => {
    await page.goto("/demo/dashboard");
    await page.getByRole("button", { name: "Edit layout" }).click();
    const grid = page.locator(".react-grid-layout").first();
    const card = grid.locator(".dash-grid-card").first();
    const grip = card.locator(".dash-grid-grip");
    await grip.hover();
    const box = (await grip.boundingBox())!;
    const right = await grid.evaluate((el) => el.getBoundingClientRect().right);
    await page.mouse.down();
    await page.mouse.move(page.viewportSize()!.width - 1, box.y + box.height / 2, { steps: 12 });
    const edge = await card.evaluate((el) => el.getBoundingClientRect().right);
    expect(Math.abs(edge - right)).toBeLessThanOrEqual(1);
    await page.mouse.up();
});

test("dragging near either edge scrolls at a bounded speed and stops on release", async ({
    page,
}) => {
    await page.goto("/demo/dashboard");
    await page.getByRole("button", { name: "Edit layout" }).click();
    const grip = page.locator(".dash-section .dash-grid-grip").nth(8);
    await grip.evaluate((el) => el.scrollIntoView({ block: "center" }));
    await grip.hover();
    const x = (await grip.boundingBox())!.x + 5;
    const scroll = () => page.evaluate(() => window.scrollY);
    const start = await scroll();
    await page.mouse.down();
    await page.mouse.move(x, 5, { steps: 6 });
    await expect.poll(scroll).toBeLessThan(start - 40);
    const top = await scroll();
    expect(start - top).toBeLessThan(400);
    await page.mouse.move(x, page.viewportSize()!.height - 5, { steps: 6 });
    await expect.poll(scroll).toBeGreaterThan(top + 40);
    await page.mouse.up();
    const end = await scroll();
    await page.evaluate(
        () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
    expect(await scroll()).toBe(end);
});

test("imports a browser layout, syncs a reset and protects a stale editor", async ({
    page,
    user,
    browser,
    request,
}) => {
    const { id } = await parseJson(
        await request.get("/api/auth/me", {
            headers: { Authorization: `Bearer ${user.token}` },
        }),
        userSchema,
    );
    await openApp(page, user);
    const account = (await user.api.snapshot()).accounts[0]!.id;
    await page.evaluate(
        ({ owner, account }) => {
            localStorage.setItem(
                `monori.dashboard.layout.v1.${owner}`,
                JSON.stringify([{ i: `account:${account}`, x: 0, y: 0, w: 24, h: 2 }]),
            );
        },
        { owner: id, account },
    );
    await gotoSection(page, "Dashboard");
    const edit = (p: Page) => p.getByRole("button", { name: "Edit layout" });
    const span = (p: Page) =>
        p
            .locator(".balance-card")
            .first()
            .evaluate((el) => {
                const grid = el.closest<HTMLElement>(".react-grid-layout")!;
                return Math.round((el.clientWidth / grid.clientWidth) * 48);
            });
    await expect(edit(page)).toBeEnabled();
    await expect.poll(() => span(page)).toBe(24);
    const other = await browser.newPage({ viewport: page.viewportSize() });
    try {
        await openApp(other, user);
        await gotoSection(other, "Dashboard");
        await edit(other).click();
        await expect.poll(() => span(other)).toBe(24);
        await edit(page).click();
        await page.getByText("Reset layout").click();
        await page.getByRole("button", { name: "Yes, reset" }).click();
        await page.getByRole("button", { name: "Save", exact: true }).click();
        await expect(edit(page)).toBeEnabled();
        await expect.poll(() => span(page)).toBe(48);
        await other.getByRole("button", { name: "Save", exact: true }).click();
        await expect(other.getByRole("alert")).toContainText("Layout changed");
        await other.getByRole("button", { name: "Cancel" }).click();
        await expect(edit(other)).toBeEnabled();
        await expect.poll(() => span(other)).toBe(48);
    } finally {
        await other.close();
    }
});

test("two equal cards fit under three minimum-width cards after saving and reloading", async ({
    page,
    user,
    request,
}) => {
    const { id } = await parseJson(
        await request.get("/api/auth/me", { headers: { Authorization: `Bearer ${user.token}` } }),
        userSchema,
    );
    await openApp(page, user);
    await page.evaluate((id) => {
        const card = (name: string, x: number, y: number, w: number) => ({
            i: `metric:${name}`,
            x,
            y,
            w,
            h: 2,
        });
        localStorage.setItem(
            `monori.dashboard.layout.v1.${id}`,
            JSON.stringify([
                card("saved", 0, 2, 5),
                card("rate", 5, 2, 5),
                card("daily", 10, 2, 5),
                card("runway", 0, 4, 7),
                card("forecast", 7, 4, 8),
                card("net", 15, 2, 11),
                card("average", 26, 2, 11),
                card("spent", 37, 2, 11),
            ]),
        );
    }, id);
    await gotoSection(page, "Dashboard");
    const main = page.locator(".react-grid-layout").first();
    const card = (name: string) =>
        main.locator(".dash-grid-card").filter({ has: page.getByText(name, { exact: true }) });
    await page.getByRole("button", { name: "Edit layout" }).click();
    const step = await main.evaluate((el) => (el.clientWidth + 12) / 96);
    await drag(page, card("Month forecast").locator(".react-resizable-handle-sw"), step, 0);
    await drag(page, card("Runway").locator(".react-resizable-handle-se"), step, 0);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("button", { name: "Edit layout" })).toBeVisible();
    await page.evaluate((id) => localStorage.removeItem(`monori.dashboard.layout.v1.${id}`), id);
    await page.reload();
    await expect
        .poll(async () => {
            const [left, right, first, last] = await Promise.all(
                ["Runway", "Month forecast", "Saved", "Daily rate"].map((name) =>
                    card(name).boundingBox(),
                ),
            );
            if (!left || !right || !first || !last) return false;
            return (
                Math.abs(left.width - right.width) <= 1 &&
                left.y === right.y &&
                left.y > first.y &&
                left.x === first.x &&
                Math.abs(right.x + right.width - last.x - last.width) <= 1 &&
                Math.abs(right.x - left.x - left.width - 12) <= 1
            );
        })
        .toBe(true);
});
