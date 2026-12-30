import { test } from "./fixtures/household.js";
import { expect, gotoSection } from "./fixtures/fixtures.js";

test("validates SQLite pages after reload and drops the private directory on logout", async ({
    page,
    household,
    request,
}) => {
    const before = await household.snapshot();
    const accountId = before.accounts.find((a) => a.name === "Everyday card")!.id;
    const oldest = before.transactions.find((t) => t.description === "Graduation dinner")!.id;
    await page.goto("/login");
    await page.evaluate((token) => {
        localStorage.setItem("monori_token", token);
        localStorage.setItem("monori_ledger_storage", "sqlite");
    }, household.token);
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
    await expect(page.locator(".tx-count")).toHaveText("816 transactions");
    await expect.poll(exists).toBe(true);
    await page.evaluate(() =>
        navigator.locks.request("monori-encrypted-ledger-v1", () => undefined),
    );
    requests.length = 0;
    await page.reload();
    await expect(page.locator(".tx-count")).toHaveText("816 transactions");
    expect(statuses).toEqual([200]);
    expect(requests).toEqual(["sqlite-table"]);
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect.poll(() => requests).toContain("sqlite-window");
    await expect(page.locator(".tx-count")).toHaveText("816 transactions");
    await expect(page.locator(`[data-transaction-id="${oldest}"]`)).toBeInViewport();
    expect(requests).not.toContain("sqlite-page");
    // A second client writes after the cache is warm: a stale SQLite page must not win.
    const created = await request.post("/api/transactions", {
        headers: { authorization: `Bearer ${household.token}` },
        data: { accountId, date: "2026-06-15", amount: -650, description: "New purchase" },
    });
    expect(created.ok()).toBeTruthy();
    await page.reload();
    await expect(page.locator(".tx-count")).toHaveText("817 transactions");
    expect(statuses).toEqual([200, 200]);
    await gotoSection(page, "Settings");
    await page.getByRole("button", { name: "Log out" }).click();
    await expect.poll(exists).toBe(false);
});
