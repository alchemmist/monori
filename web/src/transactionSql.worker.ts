import init from "@sqlite.org/sqlite-wasm";
import type { Transaction } from "./types.js";

interface Request {
    sql: string;
    rows: Transaction[];
    categories: ReadonlyMap<number | null, string>;
    accounts: Map<number, { name: string; currency: string }>;
}

// A fresh worker for each execution. Never mount the persistent ledger VFS here.
async function execute({ sql, rows, categories, accounts }: Request) {
    const { oo1, capi: c } = await init();
    const db = new oo1.DB(":memory:");
    try {
        db.exec(`PRAGMA temp_store=MEMORY;
 CREATE TABLE transactions(id INTEGER PRIMARY KEY, date TEXT, amount INTEGER, description TEXT, account TEXT, category TEXT, bank_category TEXT, comment TEXT, currency TEXT, card TEXT, is_transfer INTEGER, is_hidden INTEGER, is_split INTEGER)`);
        const ids = new Set<number>();
        db.transaction(() => {
            const insert = db.prepare(
                "INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            );
            try {
                for (const t of rows) {
                    const a = accounts.get(t.accountId);
                    insert
                        .bind([
                            t.id,
                            t.date,
                            t.amount,
                            t.description,
                            a?.name ?? "",
                            categories.get(t.categoryId) ?? null,
                            t.bankCategory,
                            t.comment,
                            (t.currency ?? "") || (a?.currency ?? ""),
                            t.card ?? "",
                            Number(t.transferId != null),
                            Number(t.hidden === true),
                            Number(Boolean(t.splits?.length)),
                        ])
                        .stepReset();
                    ids.add(t.id);
                }
            } finally {
                insert.finalize();
            }
        });
        db.exec("PRAGMA query_only=ON");
        c.sqlite3_limit(db.pointer!, c.SQLITE_LIMIT_LENGTH, 1000000);
        c.sqlite3_limit(db.pointer!, c.SQLITE_LIMIT_COLUMN, 64);
        const result = c.sqlite3_set_authorizer(
            db.pointer!,
            (_, op, table, name) => {
                if (
                    op === c.SQLITE_SELECT ||
                    op === c.SQLITE_RECURSIVE ||
                    (op === c.SQLITE_READ && table === "transactions") ||
                    (op === c.SQLITE_FUNCTION &&
                        name !== 0 &&
                        !["load_extension", "readfile", "writefile"].includes(name.toLowerCase()))
                )
                    return c.SQLITE_OK;
                return c.SQLITE_DENY;
            },
            0,
        );
        if (result !== c.SQLITE_OK) throw new Error("Cannot enable read-only mode.");
        const saveSql: string[] = [],
            columnNames: string[] = [];
        const matches = new Set<number>();
        const rowsOut: string[][] = [];
        let truncated = false;
        let index: number | undefined;
        function idColumn() {
            const names = columnNames.map((n) => n.toLowerCase());
            const i = names.indexOf("id");
            if (names.lastIndexOf("id") !== i) throw new Error("Return at most one id column.");
            return i;
        }
        db.exec({
            sql,
            saveSql,
            columnNames,
            rowMode: "stmt",
            callback: (stmt) => {
                index ??= idColumn();
                if (index < 0) {
                    if (rowsOut.length === 200) {
                        truncated = true;
                        return false;
                    }
                    rowsOut.push(
                        columnNames.map((_, i) => {
                            const value = stmt.get(i);
                            if (value instanceof Uint8Array) return `[${value.length} bytes]`;
                            const text = typeof value === "object" ? "NULL" : String(value);
                            return text.length > 256 ? text.slice(0, 256) + "…" : text;
                        }),
                    );
                    return;
                }
                const id = stmt.get(index);
                if (typeof id !== "number") throw new Error("Expected integer transaction IDs.");
                if (!ids.has(id)) throw new Error("Expected transaction IDs from this ledger.");
                matches.add(id);
            },
        });
        if (saveSql.length !== 1) throw new Error("Run one SELECT at a time.");
        return idColumn() < 0
            ? { columns: columnNames, rows: rowsOut, truncated }
            : { ids: matches };
    } finally {
        db.close();
    }
}
self.onmessage = (event: MessageEvent<Request>) => {
    void execute(event.data)
        .then((result) => self.postMessage(result))
        .catch((error: unknown) =>
            self.postMessage({
                error:
                    error instanceof Error
                        ? error.message.includes("SQLITE_AUTH")
                            ? "Read-only: select from transactions only."
                            : error.message
                        : "SQL failed",
            }),
        );
};
