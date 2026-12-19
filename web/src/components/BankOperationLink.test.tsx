import { it, expect } from "vitest";
import { renderUI, screen } from "../test/render.jsx";
import BankOperationLink from "./BankOperationLink.jsx";

it.each([
    [
        "Yandex Pay",
        "https://bank.yandex.ru/my/history?filterId=pay-card_1&modal=detail%3Aabc%2F123",
    ],
    [
        "T-Bank",
        "https://www.tbank.ru/mybank/operations/?operationId=123456789012&operationTime=1709164800000",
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
    "https://www.tbank.ru/mybank/operations/?operationId=12&operationTime=170916480000",
    "https://www.tbank.ru/mybank/operations/?operationId=12&operationTime=17091648000000",
    "https://www.tbank.ru/mybank/operations/123#x",
    "https://www.tbank.ru/mybank/operations/123456789012345678901234567890123",
    "https://www.tbank.ru/mybank/operations/?operationId=12&operationTime=1709164800000&account=x",
    "https://bank.yandex.ru/my/history?filterId=card&modal=123&token=secret",
    "javascript:alert(1)",
    "https://www.tbank.ru/mybank/operations/123?token=x",
    "https://bank.yandex.ru.evil.invalid/my/transactions-history/1",
])("hides unsupported destinations", (url) => {
    renderUI(<BankOperationLink url={url} />);
    expect(screen.queryByRole("link")).toBeNull();
});
