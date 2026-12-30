import { scenario } from "./fixtures/household.js";
import { expect, openApp, gotoSection, YEAR } from "./fixtures/fixtures.js";

scenario("statement")(
    "import counts repeated purchases against the ledger once, including on replay",
    async ({ page, prepared }) => {
        const accountId = (await prepared.snapshot()).accounts.find(
            (a) => a.name === "Dollar card",
        )!.id;
        const description = "Repeated coffee";
        const row = `10.06.${YEAR} 12:00:00;;*7221;OK;-10;USD;-10;USD;;Cafe;5812;${description}\n`;
        await openApp(page, prepared);
        await gotoSection(page, "Transactions");
        for (const inserted of [1, 0]) {
            await page.getByRole("button", { name: "Import statement" }).click();
            const chooser = page.waitForEvent("filechooser");
            await page.getByRole("button", { name: "Upload bank CSV" }).click();
            await (
                await chooser
            ).setFiles({
                name: "coffee.csv",
                mimeType: "text/csv",
                buffer: Buffer.from(row.repeat(2)),
            });
            await expect(
                page.getByText(`${2 - inserted} duplicates skipped`, { exact: true }),
            ).toBeVisible();
            const commit = page.waitForResponse("**/api/import/commit");
            await page.getByRole("button", { name: `Import ${inserted}`, exact: true }).click();
            const result = await commit;
            expect(await result.json()).toMatchObject({ inserted, skipped: 2 - inserted });
            await expect(page.getByRole("button", { name: "Upload bank CSV" })).toHaveCount(0);
            const { transactions } = await prepared.snapshot();
            expect(
                transactions.filter(
                    (t) =>
                        t.accountId === accountId &&
                        t.amount === -1000 &&
                        t.description === description,
                ),
            ).toHaveLength(2);
        }
    },
);
