import { test, expect } from "@playwright/test";

test("serves Android association and standalone web assets instead of SPA fallbacks", async ({
    page,
}) => {
    await page.goto("/");
    await expect(page.locator('link[rel="manifest"]')).toHaveAttribute(
        "href",
        "/manifest.webmanifest",
    );
    const manifest = await page.request.get("/manifest.webmanifest");
    expect(await manifest.json()).toMatchObject({ start_url: "/", display: "standalone" });
    const links = await page.request.get("/.well-known/assetlinks.json");
    expect(links.headers()["content-type"]).toContain("application/json");
    expect(await links.json()).toEqual([
        {
            relation: ["delegate_permission/common.handle_all_urls"],
            target: {
                namespace: "android_app",
                package_name: "io.monori.app",
                sha256_cert_fingerprints: [
                    expect.stringMatching(/^([A-F0-9]{2}:){31}[A-F0-9]{2}$/),
                ],
            },
        },
    ]);
    for (const size of [180, 192, 512]) {
        const dimensions = await page.evaluate(async (pixels) => {
            const icon = new Image();
            icon.src = `/monori-${pixels}.png`;
            await icon.decode();
            return [icon.width, icon.height];
        }, size);
        expect(dimensions).toEqual([size, size]);
    }
});
