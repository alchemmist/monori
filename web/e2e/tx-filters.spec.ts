import { test, expect, openApp, gotoSection, YEAR } from "./fixtures/fixtures.js";
import type { Page } from "@playwright/test";
import type { TestUser } from "./fixtures/fixtures.js";

// One seeded ledger, exercised by every filter on the transactions toolbar:
// search, category, dates, account, hidden, amount — alone and stacked. The
// rows are chosen so each filter has something only it can isolate.
const seed = async (user: TestUser) => {
    const snap = await user.api.snapshot();
    const cash = snap.accounts[0]!.id;
    const { id: card } = await user.api.createAccount({ name: "Travel Card", type: "card" });
    const { id: daily } = await user.api.createGroup("Daily");
    const { id: coffee } = await user.api.createCategory("Coffee", daily);
    const { id: rent } = await user.api.createCategory("Rent", daily);

    const rows: [string, number, number, number | null, string, string][] = [
        // description, amount (kopecks), account, category, date, comment
        ["COFFEE POINT", -35000, cash, coffee, `${YEAR}-06-10T12:00:00`, ""],
        ["RENT JUNE", -9000000, cash, rent, `${YEAR}-06-01T12:00:00`, "flat"],
        ["AIRLINE TICKET", -4500000, card, null, `${YEAR}-06-05T12:00:00`, "trip to Kazan"],
        ["SALARY", 15000000, cash, null, `${YEAR}-06-03T12:00:00`, ""],
        ["OLD PURCHASE", -120000, cash, null, `${YEAR - 1}-11-20T12:00:00`, ""],
    ];
    for (const [description, amount, accountId, categoryId, date, comment] of rows) {
        await user.api.addTransaction({
            description,
            amount,
            accountId,
            categoryId,
            date,
            comment,
        });
    }
    return { cash, card, coffee, rent };
};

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

test("search, category, date range and account each narrow the ledger on their own", async ({
    page,
    user,
}) => {
    await seed(user);
    await openApp(page, user);
    await gotoSection(page, "Transactions");
    await expect(rowCount(page)).toHaveCount(5);

    // search matches the description...
    const search = page.getByLabel("Search description or comment");
    await search.fill("coffee");
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "COFFEE POINT")).toBeVisible();
    // ...and the comment, which is not the description
    await search.fill("kazan");
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "AIRLINE TICKET")).toBeVisible();
    await search.fill("");
    await expect(rowCount(page)).toHaveCount(5);

    // one category
    await pickFilter(page, "All categories", "Coffee");
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "COFFEE POINT")).toBeVisible();

    // everything without one
    await pickFilter(page, "Coffee", "Uncategorized");
    await expect(rowCount(page)).toHaveCount(4);
    await pickFilter(page, "Coffee +1", "Coffee");
    await expect(rowCount(page)).toHaveCount(3);
    await expect(row(page, "RENT JUNE")).toHaveCount(0);
    await pickFilter(page, "Uncategorized", "All categories");

    await addFilter(page, "Date");
    await page.getByLabel("From date").fill(`${YEAR - 1}-11-20`);
    await page.getByLabel("To date").fill(`${YEAR - 1}-11-20`);
    await page.getByRole("button", { name: "Apply dates" }).click();
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "OLD PURCHASE")).toBeVisible();
    await page.getByRole("button", { name: `20.11.${YEAR - 1} – 20.11.${YEAR - 1}` }).click();
    await page.getByRole("button", { name: "Reset dates" }).click();

    // the second account, which owns exactly one row
    await pickFilter(page, "All accounts", "Travel Card");
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "AIRLINE TICKET")).toBeVisible();
    await expect(page).toHaveURL(/[?&]account=\d+/);
    await page.reload();
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "AIRLINE TICKET")).toBeVisible();
    await pickFilter(page, "Travel Card", "All accounts");
    await expect(rowCount(page)).toHaveCount(5);
});

test("the amount range covers both signs and rescales as other filters narrow", async ({
    page,
    user,
}) => {
    await seed(user);
    await openApp(page, user);
    await gotoSection(page, "Transactions");

    // the scale spans the largest expense to the largest income
    await addFilter(page, "Amount");
    const panel = page.locator(".tx-amount-filter");
    const scale = panel.locator(".tx-amount-filter__scale");
    await expect(scale).toContainText("-90000.00 ₽");
    await expect(scale).toContainText("150000.00 ₽");

    // pulling the lower handle up drops the two biggest expenses
    const lower = panel.getByRole("slider").first();
    const box = await lower.boundingBox();
    await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
    await page.mouse.down();
    await page.mouse.move(box!.x + box!.width / 2 + 90, box!.y + box!.height / 2, { steps: 10 });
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
    await page.mouse.move(track!.x + track!.width / 3, track!.y + track!.height / 2, { steps: 10 });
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
});

test("filters stack, and hidden rows join the ledger only when asked", async ({ page, user }) => {
    await seed(user);
    await openApp(page, user);
    await gotoSection(page, "Transactions");

    // hide the income, it leaves every view
    const salary = row(page, "SALARY");
    await salary.hover();
    const hidden = page.waitForResponse(
        (r) => r.request().method() === "PATCH" && r.url().includes("/api/transactions/") && r.ok(),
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
});

test("calendar endpoints, exact keyboard amounts and signs compose", async ({ page, user }) => {
    await seed(user);
    await openApp(page, user);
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
    const lower = await panel.getByRole("slider", { name: "Minimum amount slider" }).boundingBox();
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
});

test("a failed calendar download preserves the ledger and typed dates until reload", async ({
    page,
    user,
}) => {
    await seed(user);
    await page.route("**/assets/TransactionCalendar-*.js", (route) => route.abort());
    await openApp(page, user);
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
});

test("Shift resizes both amount handles around the midpoint and clamps them together", async ({
    page,
    user,
}) => {
    const snapshot = await user.api.snapshot();
    for (const amount of [0, 100000]) {
        await user.api.addTransaction({
            accountId: snapshot.accounts[0]!.id,
            date: `${YEAR}-06-01`,
            amount,
            description: `Bound ${amount}`,
        });
    }
    await openApp(page, user);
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
            await expect(panel.getByLabel("Minimum amount", { exact: true })).toHaveValue(minimum);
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
});
