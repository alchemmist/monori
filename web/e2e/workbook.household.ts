import { scenario, claim } from "./fixtures/household.js";
import { fileURLToPath } from "node:url";
import type { Page, TestInfo } from "@playwright/test";
import type { Snapshot } from "../src/types.js";
import { expect, openApp, gotoSection, switchUser, signIn, YEAR } from "./fixtures/fixtures.js";

const FIXTURE = fileURLToPath(new URL("./fixtures/template-workbook.xlsx", import.meta.url));

// Everything the workbook round-trip guarantees, keyed by names instead of
// ids so two different tenants can be compared. Order matters for groups
// (kanban order survives the trip); the rest is sorted.
function comparable(snap: Snapshot) {
    const accName = new Map(snap.accounts.map((a) => [a.id, a.name]));
    const catName = new Map(snap.categories.map((c) => [c.id, c.name]));
    const grpName = new Map(snap.groups.map((g) => [g.id, g.name]));
    const byJson = (a: unknown, b: unknown) => JSON.stringify(a).localeCompare(JSON.stringify(b));
    return {
        groups: snap.groups.map((g) => ({ name: g.name, kind: g.kind })),
        categories: snap.categories
            .map((c) => ({
                name: c.name,
                group: grpName.get(c.groupId),
                keywords: c.keywords,
            }))
            .sort(byJson),
        transactions: snap.transactions
            .map((t) => ({
                date: t.date.slice(0, 10),
                amount: t.amount,
                description: t.description,
                category: t.categoryId == null ? null : catName.get(t.categoryId),
                account: accName.get(t.accountId),
            }))
            .sort(byJson),
        budgets: snap.budgets
            .map((b) => ({
                category: catName.get(b.categoryId),
                year: b.year,
                month: b.month,
                amount: b.amount,
            }))
            .sort(byJson),
    };
}

// Drive the whole migration tab: pick the file, wait for the preview, map
// every account marker via mapAccount(marker) -> account name, import, and
// return the result summary text. Closes the tab afterwards.
async function migrate(page: Page, filePath: string, mapAccount: (marker: string) => string) {
    await gotoSection(page, "Settings");
    await page.getByRole("button", { name: "Migrate from spreadsheet" }).click();
    const tab = page.locator(".ui-tab", { hasText: "Migrate from spreadsheet" });
    await tab.locator('input[type="file"]').setInputFiles(filePath);
    await expect(tab.getByText(/groups, \d+ categories, \d+ transactions/)).toBeVisible();

    const selects = tab.locator(".gsel_field");
    const count = await selects.count();
    for (let i = 0; i < count; i++) {
        const sel = selects.nth(i);
        const label = (await sel.locator(".gsel__label").textContent()) ?? "";
        expect(label, "account marker label").toMatch(/^Account for /);
        const marker = label.replace(/^Account for\s*/, "");
        await sel.click();
        await page
            .locator(".gsel__drop")
            .getByRole("option", { name: mapAccount(marker), exact: true })
            .click();
    }

    await tab.getByRole("button", { name: "Import" }).click();
    const result = tab.getByText(/^Imported \d+ transactions/);
    await expect(result).toBeVisible();
    const text = await result.textContent();
    await tab.getByRole("button", { name: "Done" }).click();
    return text;
}

// Click Settings -> Export to Excel and save the downloaded workbook to the
// test's own output dir (download.path() may be unavailable in some runners).
async function exportWorkbook(page: Page, testInfo: TestInfo) {
    await gotoSection(page, "Settings");
    const [download] = await Promise.all([
        page.waitForEvent("download"),
        page.getByRole("button", { name: "Export to Excel" }).click(),
    ]);
    expect(download.suggestedFilename()).toBe("monori-export.xlsx");
    const out = testInfo.outputPath("monori-export.xlsx");
    await download.saveAs(out);
    return out;
}

scenario("workbook")(
    "monori data survives export and re-import into a fresh account",
    async ({ page, request, baseURL, prepared }, testInfo) => {
        await openApp(page, prepared);
        const exported = await exportWorkbook(page, testInfo);

        // world B: a brand-new tenant with same-named accounts to map onto
        const destination = await claim(baseURL, "destination");
        const userB = await signIn(request, destination.email, destination.password);
        await switchUser(page, userB);
        const result = await migrate(page, exported, (marker) => marker);
        expect(result).toContain("Imported 4 transactions (0 duplicates skipped)");

        const a = comparable(await prepared.snapshot());
        const b = comparable(await userB.api.snapshot());
        // guard against a vacuous deep-equal: the normalized shape must really
        // carry the seeded world before the two tenants are compared
        expect(a.groups).toEqual([
            { name: "Daily", kind: "expense" },
            { name: "Inflow", kind: "income" },
        ]);
        expect(a.transactions).toHaveLength(4);
        expect(a.transactions.map((t) => t.category ?? "").sort()).toEqual([
            "",
            "Cafe",
            "Groceries",
            "Salary",
        ]);
        expect(
            a.transactions.every(
                (t) => t.account != null && t.account !== "" && t.date.startsWith(`${YEAR}-`),
            ),
        ).toBe(true);
        expect(a.budgets).toHaveLength(3);
        expect(b).toEqual(a);
    },
);

scenario("template")(
    "a template workbook migrates in, exports back out with nothing lost",
    async ({ page, prepared }, testInfo) => {
        // the fixture is a miniature of the real YNAB-like template: Russian
        // T-Bank headers, keyword side table, a 2026 budget grid, two card markers

        await openApp(page, prepared);

        const markerMap: Record<string, string> = { "*1111": "Cash", "*2222": "Salary card" };
        const result = await migrate(page, FIXTURE, (marker) => markerMap[marker]!);
        expect(result).toContain("Imported 5 transactions (0 duplicates skipped)");
        expect(result).toContain("2 groups and 3 categories created");
        expect(result).toContain("3 budget cells written");

        // the imported data is really on the pages, not only in the counters
        await gotoSection(page, "Transactions");
        const row = page.locator(".tx-grid .cat-row", { hasText: "LENTA-101" });
        await expect(row).toBeVisible();
        await expect(row.locator(".gsel").last()).toContainText("Groceries");
        await gotoSection(page, "Budget");
        await expect(page.locator(".yg-row", { hasText: "Groceries" })).toBeVisible();

        // export and feed the export straight back in: every transaction must be
        // recognised as a duplicate and nothing new may appear — that is "the
        // exported file equals the imported data" checked through the product
        const before = comparable(await prepared.snapshot());
        const exported = await exportWorkbook(page, testInfo);
        const again = await migrate(page, exported, (marker) => marker);
        expect(again).toContain("Imported 0 transactions (5 duplicates skipped)");
        expect(again).toContain("0 groups and 0 categories created");

        const after = comparable(await prepared.snapshot());
        expect(after).toEqual(before);
    },
);
