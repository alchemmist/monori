const routes = [
    {
        prefix: "https://www.tbank.ru/mybank/operations/",
        name: "T-Bank",
        letter: "T",
        color: "#ffdd2d",
    },
    {
        prefix: "https://bank.yandex.ru/my/transactions-history/",
        name: "Yandex Pay",
        letter: "Я",
        color: "#ff4433",
    },
];

export default function BankOperationLink({ url }: { url: string | null | undefined }) {
    if (url == null || url === "") return null;
    const bank = routes.find(({ prefix }) => url.startsWith(prefix));
    if (
        !bank ||
        !/^(?:[0-9]{1,32}|[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12})$/i.test(
            url.slice(bank.prefix.length),
        )
    )
        return null;
    const label = `Open transaction in ${bank.name} (new tab)`;
    return (
        <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={label}
            title={label}
            onClick={(event) => event.stopPropagation()}
            style={{
                display: "inline-grid",
                placeItems: "center",
                width: 20,
                height: 20,
                flexShrink: 0,
                marginRight: 6,
                borderRadius: 6,
                fontSize: 13,
                fontWeight: 800,
                color: "#111",
                background: bank.color,
                textDecoration: "none",
            }}
        >
            {bank.letter}
        </a>
    );
}
