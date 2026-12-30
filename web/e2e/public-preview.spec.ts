import { expect, test } from "@playwright/test";

test.use({ serviceWorkers: "block" });

test("public dashboard and budget render while private data requires authentication", async ({
    baseURL,
    context,
    page,
    request,
}) => {
    if (baseURL === undefined || baseURL === "") throw new Error("Missing browser target");
    const origin = new URL(baseURL).origin;
    await context.routeWebSocket("**/*", (socket) => socket.close());
    await context.route("**/*", async (route) => {
        const resource = route.request();
        const url = new URL(resource.url());
        const handshake = resource.method() === "POST" && url.pathname === "/api/auth/demo";
        if ((!handshake && resource.method() !== "GET") || url.origin !== origin) {
            await route.abort();
            return;
        }
        await route.continue();
    });
    const snapshot = await request.get("/api/snapshot", { maxRedirects: 0 });
    expect(snapshot.status()).toBe(401);
    expect(snapshot.headers()["content-type"]).toContain("application/json");

    await page.goto("/demo/dashboard");
    await expect(page).toHaveURL(`${origin}/demo/dashboard`);
    await expect(page.getByRole("heading", { name: "Dashboard" }).first()).toBeVisible();
    await expect(page.locator(".balance-card").first()).toBeVisible();
    await expect(page.locator(".recharts-surface").first()).toBeVisible();

    await page.goto("/demo/budget");
    await expect(page).toHaveURL(`${origin}/demo/budget`);
    const budget = page.getByRole("region", { name: "Year budget grid" });
    await expect(budget).toBeVisible();
    await expect(budget.locator(".budget-cell").first()).toBeVisible();
});
