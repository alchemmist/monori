import { ActionIcon, Menu, Tooltip } from "@mantine/core";

const routes = [
    {
        prefix: "https://www.tbank.ru/mybank/operations/",
        name: "T-Bank",
        letter: "T",
        color: "var(--mantine-color-yellow-4)",
    },
    {
        prefix: "https://bank.yandex.ru/my/",
        name: "Yandex Pay",
        letter: "Я",
        color: "var(--mantine-color-red-6)",
    },
];

export default function BankOperationLink({
    url,
    account = "",
    menu,
}: {
    account?: string | undefined;
    menu?: boolean;
    url: string | null | undefined;
}) {
    if (url == null || url === "") return null;
    const bank = routes.find(({ prefix }) => url.startsWith(prefix));
    if (!bank) return null;
    const path = url.slice(bank.prefix.length);
    if (!validBankPath(path, bank.letter === "Я")) return null;
    const label = `Open transaction in ${bank.name}${account !== "" ? ` — ${account}` : ""}`;
    const icon = (
        <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="12" r="12" fill={bank.color} />
            {bank.letter === "Я" ? (
                <path
                    fill="var(--mantine-color-white)"
                    d="M16.5 4.5v15H14V6.6h-1.3c-2.2 0-3.3 1.1-3.3 2.8 0 1.6.7 2.5 2.3 3.6l1.2.8-3.7 5.7H6.3l3.4-5c-1.9-1.4-2.9-2.8-2.9-5 0-3.1 2.1-5 5.8-5z"
                />
            ) : (
                <path fill="var(--mantine-color-black)" d="M5 6h14v4l-3-1h-2.5v10h-3V9H8l-3 1z" />
            )}
        </svg>
    );
    if (menu === true)
        return (
            <Menu.Item
                component="a"
                href={url}
                target="_blank"
                rel="noopener noreferrer"
                leftSection={icon}
            >
                {label}
            </Menu.Item>
        );
    return (
        <Tooltip label={label} position="top" offset={8} openDelay={160}>
            <ActionIcon
                component="a"
                href={url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={label}
                size={30}
                radius="xl"
                variant="subtle"
            >
                {icon}
            </ActionIcon>
        </Tooltip>
    );
}

function validBankPath(path: string, pay: boolean) {
    const modal =
        pay &&
        /^history\?filterId=[a-zA-Z0-9_-]{1,128}&modal=(?:[a-zA-Z0-9_.-]|%3A|%2F|%2B|%3D){1,4096}$/.test(
            path,
        ) &&
        !path.includes("%3A%2F%2F");
    const detail = !pay && /^\?operationId=[0-9]{1,32}&operationTime=[0-9]{13}$/.test(path);
    const id = pay ? path.replace(/^transactions-history\//, "") : path;
    if (
        !detail &&
        !modal &&
        ((pay && id === path) ||
            !/^(?:[0-9]{1,32}|[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12})$/i.test(id))
    )
        return false;

    return true;
}
