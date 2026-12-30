import { scenario } from "./fixtures/household.js";
import { expect, openApp, gotoSection, reloadCurrentPage } from "./fixtures/fixtures.js";

scenario("rule-history")(
    "preview, save, open uncovered rows and confirm a history run",
    async ({ page, prepared }) => {
        const categoryId = (await prepared.snapshot()).categories[0]!.id;
        await openApp(page, prepared);
        await gotoSection(page, "Rules");
        await page.getByText("New rule", { exact: true }).click();
        await page.getByPlaceholder("Rule name").fill("Coffee shops");
        await page.getByPlaceholder("Value").fill("coffee");
        await expect(page.locator(".preview")).toContainText("Coffee cart");
        await page.getByText("Save rule", { exact: true }).click();
        await expect(page.locator(".metrics")).toContainText("1 of 3 transactions");
        await reloadCurrentPage(page);
        await expect(page.locator(".name", { hasText: "Coffee shops" })).toBeVisible();
        await page.getByText("Coverage", { exact: true }).click();
        await page.getByText("Show uncovered transactions").click();
        await expect(page).toHaveURL(/\/transactions\?selection=/);
        await expect(page.locator(".tx-grid .cat-row")).toHaveCount(2);
        await expect(page.locator(".tx-grid")).not.toContainText("Coffee cart");
        await page.goBack();
        await page.getByText("Run rules", { exact: true }).click();
        const coffee = async () =>
            (await prepared.snapshot()).transactions.find((t) => t.description === "Coffee cart");
        expect((await coffee())?.categoryId).toBeNull();
        await page.getByText("Apply 1 change").click();
        await expect.poll(async () => (await coffee())?.categoryId).toBe(categoryId);
        await page.getByText("Activity", { exact: true }).click();
        await page.getByText("Undo run").click();
        await expect.poll(async () => (await coffee())?.categoryId).toBeNull();
    },
);

scenario("rule-selection")(
    "create from a selection and recompute single-row coverage after pausing",
    async ({ page, prepared }) => {
        await openApp(page, prepared);
        await gotoSection(page, "Transactions");
        for (const description of ["Deli", "Bus"])
            await page
                .locator(".cat-row", { hasText: description })
                .locator('input[type="checkbox"]')
                .first()
                .click();
        await page.getByRole("button", { name: "Create rule", exact: true }).click();
        await page.getByPlaceholder("Rule name").fill("Selection");
        await page.getByText("Save rule", { exact: true }).click();
        await expect(page.locator(".metrics")).toContainText("2 of 3 transactions");
        await page.getByText("Coverage", { exact: true }).click();
        await page.getByText("Show uncovered transactions").click();
        await expect(page.locator(".tx-grid .cat-row")).toHaveCount(1);
        await expect(page.locator(".tx-grid")).toContainText("Train");
        const original = page.url();
        await page.goBack();
        await page.getByText("All rules", { exact: true }).click();
        await page.getByRole("switch", { name: "Selection" }).click();
        await expect(page.locator(".metrics")).toContainText("0 of 3 transactions");
        await page.getByText("Coverage", { exact: true }).click();
        await page.getByText("Show uncovered transactions").click();
        await expect(page.locator(".tx-grid .cat-row")).toHaveCount(3);
        await page.goto(original);
        await expect(page.locator(".tx-grid .cat-row")).toHaveCount(1);
    },
);

scenario("keywords")(
    "convert existing keywords and drag the winning rule below a conflicting rule",
    async ({ page, prepared }) => {
        await openApp(page, prepared);
        await gotoSection(page, "Rules");
        const convert = page
            .locator(".rule-page header")
            .getByRole("button", { name: "Convert keywords to rules" });
        await expect(convert).toBeInViewport();
        await expect(page.locator(".keyword-row")).toHaveCount(2);
        await expect(page.locator(".grid.headings")).toHaveCount(0);
        await convert.hover();
        await expect(page.getByRole("tooltip")).toContainText(
            "Existing transactions stay unchanged",
        );
        await convert.click();
        await expect(convert).toHaveCount(0);
        const handles = page.locator(".rule-page .handle");
        await expect(handles).toHaveCount(2);
        const start = await handles.first().boundingBox();
        const end = await handles.last().boundingBox();
        await page.mouse.move(start!.x + 5, start!.y + 10);
        await page.mouse.down();
        await page.mouse.move(end!.x + 5, end!.y + 30, { steps: 10 });
        const response = page.waitForResponse(
            (r) => r.url().endsWith("/api/rules") && r.request().method() === "PUT",
        );
        await page.mouse.up();
        expect((await response).ok()).toBeTruthy();
        await reloadCurrentPage(page);
        await expect(page.locator(".rule-page .name").first()).toHaveText("Travel");
        await page.getByText("Run rules", { exact: true }).click();
        await expect(page.locator(".diff strong")).toHaveText("Travel");
    },
);
