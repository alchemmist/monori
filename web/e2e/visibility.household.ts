import { test } from "./fixtures/household.js";
import { expect, gotoSection } from "./fixtures/fixtures.js";

test.beforeAll(() => {
    expect(
        process.env["E2E_PRIVATE_HISTORY"],
        "Historical visibility is restricted to the private cluster",
    ).toBe("1");
});

for (const visibility of ["visible", "debit-hidden", "credit-hidden", "both-hidden"] as const) {
    test.describe(`issue #820 ${visibility}`, () => {
        test.use({ visibility });
        test("dashboard and budget remain usable after reload", async ({ page, household }) => {
            await page.clock.setFixedTime(new Date(2026, 5, 15, 12));
            await page.addInitScript(
                (token) => localStorage.setItem("monori_token", token),
                household.token,
            );
            await page.goto("/dashboard");
            const wallet = page
                .locator(".balance-card", { hasText: "Wallet" })
                .locator(".balance-card__value");
            const card = page
                .locator(".balance-card", { hasText: "Everyday card" })
                .locator(".balance-card__value");
            const spent = page
                .locator(".kpi", { hasText: "Spent this month" })
                .locator(".kpi__value");
            const debitHidden = visibility === "debit-hidden" || visibility === "both-hidden";
            const creditHidden = visibility === "credit-hidden" || visibility === "both-hidden";
            for (let attempt = 0; attempt < 2; attempt++) {
                await expect(wallet).toContainText(creditHidden ? "35 000" : "36 000");
                // 70,856,649 kopecks in visible movements + opening; the unassigned
                // 32,100-kopek purchase is excluded from accepted account balances.
                await expect(card).toContainText(debitHidden ? "709 887" : "708 887");
                await expect(spent).toContainText("80 817");
                if (attempt === 0) await page.reload();
            }
            await gotoSection(page, "Budget");
            const row = page.locator(".yg-row", { hasText: "Groceries" });
            await expect(row.locator("td").nth(17)).toHaveText("-13 638");
            await page.reload();
            await expect(row.locator("td").nth(17)).toHaveText("-13 638");
        });
    });
}
