// Locator.waitFor backs off to 500 ms between probes. That delay must not be
// counted as application work when the navigation budget itself is 1000 ms.
export async function waitForNavigationTarget(page, selector) {
    const visible = await page.waitForFunction(
        (css) => {
            const element = document.querySelector(css);
            if (!element?.checkVisibility({ visibilityProperty: true })) return false;
            const { width, height } = element.getBoundingClientRect();
            return width > 0 && height > 0;
        },
        selector,
        { polling: "raf", timeout: 90000 },
    );
    await visible.dispose();
    // Keep Playwright's strict single-target and visibility checks as well.
    await page.locator(selector).waitFor({ state: "visible", timeout: 90000 });
}
