import { it, expect } from "vitest";
import { Menu } from "@mantine/core";
import { renderUI, screen } from "../test/render.jsx";
import BankOperationLink from "./BankOperationLink.jsx";

const stamp = Date.UTC(2024, 1, 29);

it("renders the bank action as a menu item inside row actions", async () => {
    const url = "https://www.tbank.ru/mybank/operations/123";
    renderUI(
        <Menu opened>
            <Menu.Target>
                <button>Actions</button>
            </Menu.Target>
            <Menu.Dropdown>
                <BankOperationLink url={url} menu />
            </Menu.Dropdown>
        </Menu>,
    );
    const item = await screen.findByRole("menuitem", {
        name: "Open transaction in T-Bank (new tab)",
    });
    expect(item).toHaveAttribute("href", url);
    expect(item).toHaveAttribute("target", "_blank");
    expect(item).toHaveAttribute("rel", "noopener noreferrer");
});

it.each([
    [
        "Yandex Pay",
        "https://bank.yandex.ru/my/history?filterId=pay-card_1&modal=detail%3Aabc%2F123",
    ],
    [
        "T-Bank",
        `https://www.tbank.ru/mybank/operations/?operationId=123456789012&operationTime=${stamp}`,
    ],
    ["T-Bank", "https://www.tbank.ru/mybank/operations/123"],
    ["Yandex Pay", "https://bank.yandex.ru/my/transactions-history/456"],
])("opens exact %s transaction privately", (name, url) => {
    renderUI(<BankOperationLink url={url} />);
    const link = screen.getByRole("link", { name: `Open transaction in ${name} (new tab)` });
    expect(link.getAttribute("href")).toBe(url);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
});
it.each([
    undefined,
    null,
    "",
    "https://bank.yandex.ru/my/123",
    "https://bank.yandex.ru/my/history?filterId=test&modal=abc%3A%2F%2Fexample",
    "https://bank.yandex.ru/my/history?filterId=test&modal=a%20b",
    "https://www.tbank.ru/mybank/operations/?operationId=12&operationTime=123",
    `https://www.tbank.ru/mybank/operations/?operationId=12&operationTime=${stamp}0`,
    "https://www.tbank.ru/mybank/operations/123#x",
    "https://www.tbank.ru/mybank/operations/123456789012345678901234567890123",
    `https://www.tbank.ru/mybank/operations/?operationId=12&operationTime=${stamp}&account=x`,
    "https://bank.yandex.ru/my/history?filterId=card&modal=123&token=secret",
    "javascript:alert(1)",
    "https://www.tbank.ru/mybank/operations/123?token=x",
    "https://bank.yandex.ru.evil.invalid/my/transactions-history/1",
])("hides unsupported destinations", (url) => {
    renderUI(<BankOperationLink url={url} />);
    expect(screen.queryByRole("link")).toBeNull();
});
