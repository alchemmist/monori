export const selectionWidth = 36;
export const allColumns = [
    { label: "Date", width: 128, min: 122 },
    { label: "Description", width: undefined, min: 100 },
    { label: "Amount", width: 128, min: 96 },
    { label: "Currency", width: 96, min: 84 },
    { label: "Card", width: 78, min: 66 },
    { label: "Bank category", width: 144, min: 130 },
    { label: "Account", width: 132, min: 96 },
    { label: "Category", width: 146, min: 98 },
    { label: "Comment", width: 166, min: 112 },
] as const;

export type Column = (typeof allColumns)[number]["label"];
const key = "monori.transactions.hiddenColumns.v1";
export const allLabels = allColumns.map((c) => c.label);

export function loadColumns(): Column[] {
    try {
        const hidden: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
        if (Array.isArray(hidden)) {
            const visible = allLabels.filter((label) => !hidden.includes(label));
            if (visible.length) return visible;
        }
    } catch {
        // Invalid preferences must not block the ledger.
    }
    return allLabels;
}

export function saveColumns(visible: Column[]) {
    try {
        localStorage.setItem(
            key,
            JSON.stringify(allLabels.filter((label) => !visible.includes(label))),
        );
    } catch {
        // The current view still works without persistent storage.
    }
}
