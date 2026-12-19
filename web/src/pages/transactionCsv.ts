import type { Id, Transaction } from "../types.js";

function field(value: string) {
    // Quoting alone does not stop spreadsheets from evaluating pasted formulas.
    const text = /^\s*[=+@-]|^[\t\r\n]/.test(value) ? `'${value}` : value;
    return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

export function transactionCsv(
    transactions: Transaction[],
    accounts: ReadonlyMap<Id, { name: string }>,
    categories: ReadonlyMap<Id, { name: string }>,
) {
    const lines = ["Date,Description,Amount,Bank category,Account,Category,Comment"];
    for (const t of transactions) {
        const category =
            t.splits && t.splits.length > 0
                ? t.splits.map((part) => categories.get(part.categoryId)?.name).join("; ")
                : t.categoryId == null
                  ? ""
                  : categories.get(t.categoryId)?.name;
        lines.push(
            [
                field(t.date.slice(0, 10)),
                field(t.description),
                (t.amount / 100).toFixed(2),
                field(t.bankCategory),
                field(accounts.get(t.accountId)?.name ?? ""),
                field(category ?? ""),
                field(t.comment),
            ].join(","),
        );
    }
    return lines.join("\r\n");
}
