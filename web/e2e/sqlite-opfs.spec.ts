import { expect, gotoSection, test } from "./fixtures/fixtures.js";

test("validates SQLite pages after reload and drops the private directory on logout", async ({
    page,
    user,
}) => {
    const accountId = (await user.api.snapshot()).accounts[0]!.id;
    for (let i = 0; i < 101; i++)
        await user.api.addTransaction({ accountId, amount: -500, description: "OPFS purchase" });
    const oldest = (await user.api.snapshot()).transactions[0]!.id;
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
    const requests: string[] = [];
    await page.addInitScript(() => {
        window.Worker = class extends Worker {
            override postMessage(
                message: unknown,
                options: Transferable[] | StructuredSerializeOptions = {},
            ) {
                if (
                    message !== null &&
                    typeof message === "object" &&
                    "directory" in message &&
                    "address" in message
                ) {
                    const mode =
                        "window" in message
                            ? Array.isArray(message.window)
                                ? "window"
                                : "table"
                            : "page";
                    console.info("sqlite-" + mode);
                }
                if (Array.isArray(options)) super.postMessage(message, options);
                else super.postMessage(message, options);
            }
        };
    });
    page.on("console", (msg) => {
        if (msg.text().startsWith("sqlite-")) requests.push(msg.text());
    });
    await page.goto("/transactions");
    await expect(page.locator(".tx-count")).toHaveText("101 transactions");
    await expect.poll(exists).toBe(true);
    await page.evaluate(() =>
        navigator.locks.request("monori-encrypted-ledger-v1", () => undefined),
    );
    requests.length = 0;
    await page.reload();
    await expect(page.locator(".tx-count")).toHaveText("101 transactions");
    expect(statuses).toEqual([200]);
    expect(requests).toEqual(["sqlite-table"]);
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect.poll(() => requests).toContain("sqlite-window");
    await expect(page.locator(".tx-count")).toHaveText("101 transactions");
    await expect(page.locator(`[data-transaction-id="${oldest}"]`)).toBeInViewport();
    expect(requests).not.toContain("sqlite-page");
    await user.api.addTransaction({ accountId, amount: -650, description: "New purchase" });
    await page.reload();
    await expect(page.locator(".tx-count")).toHaveText("102 transactions");
    expect(statuses).toEqual([200, 200]);
    await gotoSection(page, "Settings");
    await page.getByRole("button", { name: "Log out" }).click();
    await expect.poll(exists).toBe(false);
});
