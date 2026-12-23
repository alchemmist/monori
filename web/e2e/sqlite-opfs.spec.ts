import { expect, gotoSection, test } from "./fixtures/fixtures.js";

test("validates SQLite pages after reload and drops the private directory on logout", async ({
    page,
    user,
}) => {
    const accountId = (await user.api.snapshot()).accounts[0]!.id;
    for (let i = 0; i < 101; i++)
        await user.api.addTransaction({ accountId, amount: -500, description: "OPFS purchase" });
    await page.goto("/login");
    await page.evaluate((token) => {
        localStorage.setItem("monori_token", token);
        localStorage.setItem("monori_ledger_storage", "sqlite");
    }, user.token);
    const statuses: number[] = [];
    page.on("response", (response) => {
        if (new URL(response.url()).pathname === "/api/transactions")
            statuses.push(response.status());
    });
    const exists = () =>
        page.evaluate(async () => {
            const root = await navigator.storage.getDirectory();
            return root.getDirectoryHandle("monori-encrypted-ledger-v1").then(
                () => true,
                () => false,
            );
        });
    await page.goto("/transactions");
    await expect(page.locator(".tx-count")).toHaveText("101 transactions");
    await expect.poll(exists).toBe(true);
    await page.evaluate(() =>
        navigator.locks.request("monori-encrypted-ledger-v1", () => undefined),
    );
    await page.reload();
    await expect(page.locator(".tx-count")).toHaveText("101 transactions");
    expect(statuses).toEqual([200]);
    await user.api.addTransaction({ accountId, amount: -650, description: "New purchase" });
    await page.reload();
    await expect(page.locator(".tx-count")).toHaveText("102 transactions");
    expect(statuses).toEqual([200, 200]);
    await gotoSection(page, "Settings");
    await page.getByRole("button", { name: "Log out" }).click();
    await expect.poll(exists).toBe(false);
});
