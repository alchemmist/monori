import { scenario } from "./fixtures/household.js";
import { expect, openApp, gotoSection, YEAR } from "./fixtures/fixtures.js";
import type { Page } from "@playwright/test";
const row = (page: Page, text: string) => page.locator(".tx-grid .cat-row", { hasText: text });
const rowCount = (page: Page) => page.locator(".tx-grid .cat-row");

async function addFilter(page: Page, name: string) {
    await page.getByRole("button", { name: "Add filter" }).click();
    await page.getByRole("menuitem", { name, exact: true }).click();
}

// the toolbar selects are InlineSelect buttons (.gsel) with a shared dropdown
const pickFilter = async (page: Page, current: string, option: string) => {
    if (current.startsWith("All "))
        await addFilter(page, current === "All accounts" ? "Account" : "Category");
    else await page.locator(".budget-toolbar .gsel", { hasText: current }).click();
    await page.locator(".gsel__drop").getByRole("option", { name: option, exact: true }).click();
    await page.keyboard.press("Escape");
};

scenario("filters")(
    "the amount range covers both signs and rescales as other filters narrow",
    async ({ page, prepared }) => {
        await openApp(page, prepared);
        await gotoSection(page, "Transactions");

        // the scale spans the largest expense to the largest income
        await addFilter(page, "Amount");
        const panel = page.locator(".tx-amount-filter");
        const scale = panel.locator(".tx-amount-filter__scale");
        await expect(scale).toContainText("-90000.00 ₽");
        await expect(scale).toContainText("150000.00 ₽");

        // pulling the lower handle up drops the two biggest expenses
        const lower = panel.getByRole("slider", { name: "Minimum amount slider" });
        // Wait for the popover position and scale to settle before measuring the track.
        await lower.hover();
        const range = await panel.locator(".mantine-RangeSlider-track").boundingBox();
        const box = await lower.boundingBox();
        await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
        await page.mouse.down();
        await page.mouse.move(range!.x + range!.width * 0.35, box!.y + box!.height / 2, {
            steps: 10,
        });
        await expect
            .poll(async () => Number(await lower.getAttribute("aria-valuenow")))
            .toBeGreaterThan(-4500000);
        await page.mouse.up();
        await expect(row(page, "RENT JUNE")).toHaveCount(0);
        await expect(row(page, "AIRLINE TICKET")).toHaveCount(0);
        await expect(row(page, "SALARY")).toBeVisible();
        // the button stays compact and the panel counts what survived
        await expect(page.locator(".tx-amount-filter__button")).toHaveText("Amount");
        await expect(page.locator(".tx-amount-filter__button")).toHaveAttribute(
            "data-variant",
            "light",
        );
        await expect(panel.locator(".tx-amount-filter__foot")).toContainText("of 5 shown");

        await panel.getByRole("button", { name: "All", exact: true }).click();
        await expect(rowCount(page)).toHaveCount(5);

        await panel.getByLabel("Minimum amount", { exact: true }).fill("200000");
        await expect(rowCount(page)).toHaveCount(0);
        const track = await panel.locator(".mantine-RangeSlider-track").boundingBox();
        await page.mouse.move(track!.x + track!.width / 4, track!.y + track!.height / 2);
        await page.mouse.down();
        await page.mouse.move(track!.x + track!.width / 3, track!.y + track!.height / 2, {
            steps: 10,
        });
        await page.mouse.up();
        await expect(row(page, "SALARY")).toBeVisible();
        await panel.getByRole("button", { name: "All", exact: true }).click();
        await expect(rowCount(page)).toHaveCount(5);

        // narrowing another filter rescales the slider to what is left
        await page.keyboard.press("Escape");
        await pickFilter(page, "All categories", "Uncategorized");
        await page.locator(".tx-amount-filter__button").click();
        await expect(scale).toContainText("-45000.00 ₽");
        await expect(scale).not.toContainText("-90000.00 ₽");

        await page.keyboard.press("Escape");
        await pickFilter(page, "All accounts", "Travel Card");
        await page.locator(".tx-amount-filter__button").click();
        await expect(panel.getByRole("slider")).toHaveCount(0);
        await panel.getByLabel("Minimum amount", { exact: true }).fill("0");
        await expect(rowCount(page)).toHaveCount(0);
        await panel.getByRole("button", { name: "All", exact: true }).click();
        await expect(row(page, "AIRLINE TICKET")).toBeVisible();
    },
);

scenario("filters")(
    "filters stack, and hidden rows join the ledger only when asked",
    async ({ page, prepared }) => {
        await openApp(page, prepared);
        await gotoSection(page, "Transactions");

        // hide the income, it leaves every view
        const salary = row(page, "SALARY");
        await salary.hover();
        const hidden = page.waitForResponse(
            (r) =>
                r.request().method() === "PATCH" &&
                r.url().includes("/api/transactions/") &&
                r.ok(),
        );
        await salary.getByRole("checkbox").check();
        await page.getByRole("button", { name: "Hide transaction", exact: true }).click();
        await hidden;
        await expect(rowCount(page)).toHaveCount(4);

        // the toggle brings it back, highlighted, and the amount scale grows with it
        await page.getByRole("button", { name: "Hide", exact: true }).click();
        await page.getByRole("checkbox", { name: /^Hidden/ }).click();
        await page.keyboard.press("Escape");
        await expect(page.locator(".tx-grid .tx-hidden-row", { hasText: "SALARY" })).toBeVisible();
        await addFilter(page, "Amount");
        await expect(page.locator(".tx-amount-filter__scale")).toContainText("150000.00 ₽");
        await page.keyboard.press("Escape");

        // search + category + account stack instead of replacing each other
        await page.getByRole("button", { name: "Hide", exact: true }).click();
        await page.getByRole("checkbox", { name: /^Hidden/ }).click();
        await page.keyboard.press("Escape");
        await pickFilter(page, "All categories", "Uncategorized");
        await expect(rowCount(page)).toHaveCount(2); // ticket + old purchase
        await pickFilter(page, "All accounts", "Travel Card");
        await expect(rowCount(page)).toHaveCount(1);
        await expect(row(page, "AIRLINE TICKET")).toBeVisible();
        await page.getByLabel("Search description or comment").fill("coffee");
        // coffee is on the other account and has a category: nothing can match
        await expect(rowCount(page)).toHaveCount(0);
        await expect(page.locator(".tx-grid")).toContainText("Nothing found");
    },
);

scenario("filters")(
    "calendar endpoints, exact keyboard amounts and signs compose",
    async ({ page, prepared }) => {
        await openApp(page, prepared);
        await gotoSection(page, "Transactions");
        await addFilter(page, "Date");
        await page.getByRole("button", { name: `1 June ${YEAR}`, exact: true }).click();
        await page.getByRole("button", { name: `10 June ${YEAR}`, exact: true }).click();
        await page.getByRole("button", { name: "Apply dates" }).click();
        await expect(rowCount(page)).toHaveCount(4);
        await expect(row(page, "RENT JUNE")).toBeVisible();
        await expect(row(page, "COFFEE POINT")).toBeVisible();
        await expect(row(page, "OLD PURCHASE")).toHaveCount(0);

        await addFilter(page, "Amount");
        const panel = page.locator(".tx-amount-filter");
        await panel.getByLabel("Minimum amount", { exact: true }).fill("-350,00");
        await panel.getByLabel("Maximum amount", { exact: true }).fill("-350.00");
        await expect(rowCount(page)).toHaveCount(1);
        await expect(row(page, "COFFEE POINT")).toBeVisible();
        await panel.getByLabel("Maximum amount", { exact: true }).fill("-400");
        await expect(panel.getByRole("alert")).toContainText("Minimum must not exceed maximum");
        await page.keyboard.press("Escape");
        await page.locator(".tx-amount-filter__button").click();
        await expect(panel.getByRole("alert")).toHaveCount(0);
        await expect(panel.getByLabel("Maximum amount", { exact: true })).toHaveValue("-350.00");
        await expect(row(page, "COFFEE POINT")).toBeVisible();
        await panel.getByRole("button", { name: "All", exact: true }).click();
        await panel.getByText("Positive", { exact: true }).click();
        await expect(rowCount(page)).toHaveCount(1);
        await expect(row(page, "SALARY")).toBeVisible();
        await expect(panel.getByLabel("Minimum amount", { exact: true })).toHaveValue("0.00");
        await expect(panel.getByLabel("Maximum amount", { exact: true })).toHaveValue("150000.00");
        const lower = await panel
            .getByRole("slider", { name: "Minimum amount slider" })
            .boundingBox();
        await page.mouse.move(lower!.x + lower!.width / 2, lower!.y + lower!.height / 2);
        await page.mouse.down();
        await page.mouse.move(lower!.x + lower!.width / 2 - 15, lower!.y + lower!.height / 2, {
            steps: 5,
        });
        await page.mouse.up();
        await expect(row(page, "COFFEE POINT")).toBeVisible();
        await expect(panel.getByLabel("Maximum amount", { exact: true })).toHaveValue("150000.00");
        await panel.getByText("Negative", { exact: true }).click();
        await expect(rowCount(page)).toHaveCount(3);
        await expect(row(page, "SALARY")).toHaveCount(0);
        await panel.getByRole("button", { name: "All", exact: true }).click();
        await expect(rowCount(page)).toHaveCount(4);
    },
);

scenario("filters")(
    "a failed calendar download preserves the ledger and typed dates until reload",
    async ({ page, prepared }) => {
        await page.route("**/assets/TransactionCalendar-*.js", (route) => route.abort());
        await openApp(page, prepared);
        await gotoSection(page, "Transactions");
        await expect(rowCount(page)).toHaveCount(5);
        await addFilter(page, "Date");
        await expect(page.getByRole("alert")).toContainText("Calendar could not load");
        await page.getByLabel("From date").fill(`${YEAR}-06-01`);
        await page.getByLabel("To date").fill(`${YEAR}-06-10`);
        await page.getByRole("button", { name: "Apply dates" }).click();
        await expect(rowCount(page)).toHaveCount(4);
        await page.getByRole("button", { name: `01.06.${YEAR} – 10.06.${YEAR}` }).click();
        await page.unroute("**/assets/TransactionCalendar-*.js");
        await Promise.all([
            page.waitForEvent("load"),
            page.getByRole("button", { name: "Reload page" }).click(),
        ]);
        await expect(page.getByRole("heading", { name: "Transactions" })).toBeVisible();
        await expect(rowCount(page)).toHaveCount(4);
        await page.getByRole("button", { name: `01.06.${YEAR} – 10.06.${YEAR}` }).click();
        await expect(page.getByRole("button", { name: "Choose month" })).toBeVisible();
        await expect(page.getByRole("alert")).toHaveCount(0);
    },
);

scenario("bounds")(
    "Shift resizes both amount handles around the midpoint and clamps them together",
    async ({ page, prepared }) => {
        await openApp(page, prepared);
        await gotoSection(page, "Transactions");
        await addFilter(page, "Amount");
        const panel = page.locator(".tx-amount-filter");
        await expect(
            panel.getByText("Hold Shift while dragging to resize around the midpoint."),
        ).toBeVisible();
        for (const [index, delta, shift, minimum, maximum] of [
            [0, 50, true, "150.00", "450.00"],
            [0, -50, true, "50.00", "550.00"],
            [1, -50, true, "150.00", "450.00"],
            [1, 50, true, "50.00", "550.00"],
            [0, -500, true, "0.00", "600.00"],
            [1, 500, true, "0.00", "600.00"],
            [0, 500, true, "300.00", "300.00"],
            [1, -500, true, "300.00", "300.00"],
            [0, 50, false, "150.00", "500.00"],
        ] as const) {
            await panel.getByLabel("Minimum amount", { exact: true }).fill("");
            await panel.getByLabel("Maximum amount", { exact: true }).fill("500");
            await panel.getByLabel("Minimum amount", { exact: true }).fill("100");
            const thumb = await panel.getByRole("slider").nth(index).boundingBox();
            const track = await panel.locator(".mantine-RangeSlider-track").boundingBox();
            if (shift) await page.keyboard.down("Shift");
            await page.mouse.move(thumb!.x + thumb!.width / 2, thumb!.y + thumb!.height / 2);
            await page.mouse.down();
            await page.mouse.move(
                thumb!.x + thumb!.width / 2 + (delta / 1000) * track!.width,
                thumb!.y + thumb!.height / 2,
                { steps: 10 },
            );
            await page.mouse.up();
            if (shift) await page.keyboard.up("Shift");
            if (shift) {
                await expect(panel.getByLabel("Minimum amount", { exact: true })).toHaveValue(
                    minimum,
                );
            } else {
                expect(
                    Number(await panel.getByLabel("Minimum amount", { exact: true }).inputValue()),
                ).toBeGreaterThan(100);
            }
            await expect(panel.getByLabel("Maximum amount", { exact: true })).toHaveValue(maximum);
        }
        await panel.getByRole("button", { name: "All", exact: true }).click();
        await panel.getByLabel("Minimum amount", { exact: true }).fill("-90071992547409.89");
        await panel.getByLabel("Maximum amount", { exact: true }).fill("90071992547409.90");
        const lower = await panel.getByRole("slider").first().boundingBox();
        const track = await panel.locator(".mantine-RangeSlider-track").boundingBox();
        await page.keyboard.down("Shift");
        await page.mouse.move(lower!.x + lower!.width / 2, lower!.y + lower!.height / 2);
        await page.mouse.down();
        await page.mouse.move(track!.x + track!.width, lower!.y + lower!.height / 2, { steps: 10 });
        await page.mouse.up();
        await page.keyboard.up("Shift");
        await expect(panel.getByLabel("Minimum amount", { exact: true })).toHaveValue("0.00");
        await expect(panel.getByLabel("Maximum amount", { exact: true })).toHaveValue("0.01");
        await expect(panel.getByRole("alert")).toHaveCount(0);
        await expect(row(page, "Bound 0")).toBeVisible();
        await expect(page.getByTitle("Filter by amount")).toHaveText("Amount");
    },
);
