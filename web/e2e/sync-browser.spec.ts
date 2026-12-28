import AxeBuilder from "@axe-core/playwright";
import { offline } from "./fixtures/household.js";
import { expect, openApp, gotoSection, reloadCurrentPage } from "./fixtures/fixtures.js";

const test = offline("sync");
test.skip(
    process.env["OFFLINE_SYNC_BROWSER"] !== "1" ||
        process.env["E2E_BASE_URL"] !== "http://127.0.0.1:18079",
    "Requires the isolated offline connector",
);
for (const archive of [false, true]) {
    test(`keeps a ${archive ? "full archive" : "weekly"} question across reload and completes by keyboard`, async ({
        page,
        user,
    }) => {
        const name = "LongAccountName".repeat(4);
        const account = (await user.api.snapshot()).accounts.find((a) => a.name === name)!;
        await openApp(page, user);
        await gotoSection(page, "Accounts");
        const actions = page
            .locator(".account-row")
            .filter({ hasText: name })
            .getByRole("button", { name: "Actions" });
        const dialog = page.locator(".ui-tab");
        const checkWidth = async () => {
            await expect(dialog).toBeVisible();
            await expect
                .poll(() =>
                    dialog.locator(".ui-tab__inner").evaluate((el) => {
                        const { left, right } = el.getBoundingClientRect();
                        return Math.max(
                            el.scrollWidth - el.clientWidth,
                            -left,
                            right - window.innerWidth,
                        );
                    }),
                )
                .toBeLessThanOrEqual(1);
            await expect
                .poll(() =>
                    dialog
                        .locator(".ui-tab__content")
                        .evaluate((el) => el.scrollWidth - el.clientWidth),
                )
                .toBeLessThanOrEqual(1);
        };
        const checkAccessibility = async () => {
            const report = await new AxeBuilder({ page }).include(".ui-tab").analyze();
            expect(
                report.violations.filter((v) => v.impact === "critical" || v.impact === "serious"),
            ).toEqual([]);
        };
        await actions.press("Enter");
        await page.getByRole("menuitem", { name: "Connect bank" }).press("Enter");
        await expect(dialog.getByText(/Connects to Offline Bank/)).toBeVisible();
        await page.setViewportSize({ width: 320, height: 680 });
        const period = dialog.getByLabel("Sync period");
        await expect(dialog.getByRole("button", { name: "Last day" })).toHaveAttribute(
            "aria-pressed",
            "true",
        );
        await period.selectText();
        await period.press("2");
        await expect(period).toHaveValue("2");
        await expect(dialog.getByRole("button", { name: "Connect & sync" })).toBeDisabled();
        await checkWidth();
        await checkAccessibility();
        await period.press("Tab");
        const calendar = dialog.getByRole("button", { name: "Open calendar" });
        await expect(calendar).toBeFocused();
        await calendar.press("Enter");
        await expect(page.getByRole("button", { name: "Previous month" })).toBeVisible();
        await page.keyboard.press("Escape");
        await page.setViewportSize({ width: 360, height: 720 });
        await checkWidth();
        await page.clock.fastForward(1000);
        const shortcut = dialog.getByRole("button", { name: archive ? "All time" : "Last week" });
        await shortcut.press("Enter");
        await expect(shortcut).toHaveAttribute("aria-pressed", "true");
        if (archive) {
            await expect(dialog.getByText(/confirm the start/)).toBeVisible();
            await checkWidth();
            await checkAccessibility();
        }
        const submit = dialog.getByRole("button", { name: "Connect & sync" });
        await dialog.getByRole("button", { name: "Reset", exact: true }).press("Tab");
        await page.keyboard.press("Tab");
        await expect(submit).toBeFocused();
        await page.keyboard.press("Enter");
        await expect(dialog.getByText("Bank confirmation required")).toBeVisible();
        await dialog.getByRole("button", { name: "Collapse Bank sync" }).press("Enter");
        await expect(actions).toBeEnabled();
        await dialog.getByRole("button", { name: "Expand Bank sync" }).press("Enter");
        await expect(dialog.getByText("Bank confirmation required")).toBeVisible();
        await checkWidth();
        await checkAccessibility();
        await dialog.getByRole("button", { name: "Close Bank sync" }).press("Enter");
        await expect(dialog).toBeHidden();
        await expect(actions).toBeFocused();
        await reloadCurrentPage(page);
        await actions.press("Enter");
        await page.getByRole("menuitem", { name: "Bank sync" }).press("Enter");
        await dialog.getByRole("button", { name: "Continue sign-in" }).press("Enter");
        const code = dialog.getByLabel("SMS code");
        await expect(code).toBeFocused();
        await page.keyboard.type("123456");
        await dialog.getByRole("button", { name: "Confirm" }).press("Enter");
        await expect(dialog.getByText("Sync finished")).toBeVisible();
        await expect(dialog.getByText(archive ? /2 saved/ : /1 saved/)).toBeVisible();
        await checkWidth();
        const saved = await user.api.snapshot();
        const rows = saved.transactions.filter((t) => t.accountId === account.id);
        expect(rows).toHaveLength(archive ? 2 : 1);
        expect(rows.some((t) => t.date.startsWith("2019-01-31"))).toBe(archive);
        if (archive) {
            await dialog.getByRole("button", { name: "Close Bank sync" }).press("Enter");
            await actions.press("Enter");
            await page.getByRole("menuitem", { name: "Bank sync" }).press("Enter");
            await dialog.getByRole("button", { name: /Automatic sync interval/ }).click();
            await page.getByRole("option", { name: "Every 12 hours" }).click();
            await dialog.getByRole("button", { name: "Enable schedule" }).press("Enter");
            await expect(dialog.getByText(/Every 12 hours · Next/)).toBeVisible();
            await checkWidth();
            await checkAccessibility();
            await dialog.getByRole("button", { name: "Remove schedule" }).press("Enter");
            await expect(dialog.getByText("Automatic sync is off.")).toBeVisible();
        }
    });
}
