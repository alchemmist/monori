import { expect, test } from "@playwright/test";

test("the cover paints before JS, survives dashboard staging and blocks clicks", async ({
    page,
}) => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
        release = resolve;
    });
    await page.route(/\/assets\/index-.*\.js$|\/src\/main\.[jt]sx$/, async (route) => {
        await gate;
        await route.continue();
    });
    await page.goto("/demo/dashboard", { waitUntil: "commit" });
    const cover = page.locator(".loader-overlay");
    const coin = page.locator(".loader-overlay .mint__coin");
    // the static cover and the React loader must stay the same markup
    await expect(cover.locator(".mint__coin i")).toHaveCount(3);
    await expect(cover.locator(".mint__star")).toHaveCount(3);
    await expect(page.locator("#root")).toBeEmpty();
    await page.evaluate(() => {
        window.dispatchEvent(new ErrorEvent("error", { filename: location.origin + "/other.js" }));
    });
    await expect(cover.locator(".loader-overlay__error")).toHaveAttribute("hidden", "");
    const client = await page.context().newCDPSession(page);
    await client.send("Performance.enable");
    const layouts = async () =>
        (await client.send("Performance.getMetrics")).metrics.find(
            (metric) => metric.name === "LayoutCount",
        )!.value;
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    const before = await layouts();
    await coin.evaluate(async (el) => {
        const turn = el.getAnimations()[0]!;
        await turn.ready;
        const start = Number(turn.currentTime);
        for (let i = 0; i < 15; i++) await new Promise(requestAnimationFrame);
        if (Number(turn.currentTime) <= start) throw new Error("Coin is not rotating");
    });
    expect((await layouts()) - before).toBeLessThan(3);
    await page.evaluate(() => {
        const check = () => {
            if (
                Array.from(document.querySelectorAll(".mint")).filter(
                    (el) => el.getClientRects().length,
                ).length > 1
            )
                document.body.dataset["duplicate"] = "yes";
            if (
                document.querySelector(".covering") &&
                !document.elementFromPoint(10, 10)?.closest(".loader-overlay")
            )
                document.body.dataset["leak"] = "yes";
            if (document.querySelector(".loader-overlay")?.getClientRects().length === 1)
                requestAnimationFrame(check);
        };
        check();
    });
    release();
    await expect(page.getByRole("heading", { name: "Dashboard" }).first()).toBeVisible();
    await expect(coin).toBeHidden();
    await expect(page.locator("body")).not.toHaveAttribute("data-duplicate", "yes");
    await expect(page.locator("body")).not.toHaveAttribute("data-leak", "yes");
    await expect(page.locator(".recharts-surface").first()).toBeVisible();
});

test("blocked storage offers recovery instead of an endless cover", async ({ page }) => {
    await page.addInitScript(() =>
        Object.defineProperty(window, "localStorage", {
            get() {
                throw new DOMException("disabled", "SecurityError");
            },
        }),
    );
    await page.goto("/budget");
    await expect(page.getByText("Allow browser storage to sign in.")).toBeVisible();
    await expect(page.locator(".loader-overlay")).toBeHidden();
});

test("a bundle that never arrives surfaces a note instead of an endless cover", async ({
    page,
}) => {
    await page.route(/\/assets\/index-.*\.js$|\/src\/main\.[jt]sx$/, (route) => route.abort());
    await page.goto("/demo/dashboard", { waitUntil: "commit" });
    await expect(
        page.getByText("Still loading? Check your connection, then reload the page."),
    ).toBeVisible();
});

test("an entry bundle that crashes while evaluating surfaces the same note", async ({ page }) => {
    await page.route(/\/assets\/index-.*\.js$|\/src\/main\.[jt]sx$/, (route) =>
        route.fulfill({
            contentType: "text/javascript",
            body: "throw new Error('entry crashed');",
        }),
    );
    await page.goto("/demo/dashboard", { waitUntil: "commit" });
    await expect(
        page.getByText("Still loading? Check your connection, then reload the page."),
    ).toBeVisible();
});

test("a transient session failure permits retry and reduced motion stays static", async ({
    page,
}) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.addInitScript(() => localStorage.setItem("monori_token", "test"));
    let calls = 0;
    await page.route("**/api/auth/me", (route) =>
        route.fulfill({ status: ++calls === 1 ? 503 : 401, json: { detail: "unavailable" } }),
    );
    await page.goto("/budget");
    const retry = page.getByRole("button", { name: "Retry" });
    await expect(retry).toBeVisible();
    expect(await page.evaluate(() => localStorage.getItem("monori_token"))).toBe("test");
    await expect(page.locator(".loader-overlay .mint__coin")).toHaveCSS("animation-name", "none");
    await retry.click();
    await expect(page).toHaveURL(/\/login$/);
    expect(await page.evaluate(() => localStorage.getItem("monori_token"))).toBeNull();
});

test("budget centers the loader while session verification is pending", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("monori_token", "test"));
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
        release = resolve;
    });
    await page.route("**/api/auth/me", async (route) => {
        await gate;
        await route.fulfill({ status: 401, json: {} });
    });
    try {
        await page.goto("/budget");
        await page.locator(".loader-overlay").evaluate((cover) => cover.remove());
        const mint = page.locator("#root > .page-loader .mint");
        await expect(mint).toBeVisible();
        for (const viewport of [
            { width: 1600, height: 900 },
            { width: 390, height: 844 },
        ]) {
            await page.setViewportSize(viewport);
            const box = (await mint.boundingBox())!;
            expect(box.x + box.width / 2).toBeCloseTo(viewport.width / 2, 0);
            expect(box.y + box.height / 2).toBeCloseTo(viewport.height / 2, 0);
        }
    } finally {
        release();
    }
});

test("welcome shows one inline coin while Shell loads", async ({ page }) => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
        release = resolve;
    });
    const shell = /\/Shell(?:-.*\.js|\.[jt]sx)$/;
    await page.route(shell, async (route) => {
        await gate;
        await route.continue();
    });
    const requested = page.waitForRequest(shell);
    await page.goto("/welcome", { waitUntil: "commit" });
    await requested;
    await expect(page.locator("#root > .page-loader .mint")).toBeVisible();
    await expect(page.locator(".mint:visible")).toHaveCount(1);
    release();
    await expect(page.locator(".page-loader")).toHaveCount(0);
});
