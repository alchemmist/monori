import init from "@sqlite.org/sqlite-wasm";
import type { PageRequest } from "./sqlitePages.js";
import { sealRecords, openRecords, openWindow, seal, open as decrypt } from "./sqliteRecords.js";

async function open(directory: string) {
    const sqlite = await init();
    return sqlite.installOpfsSAHPoolVfs({ directory, initialCapacity: 3 });
}
let pool: Awaited<ReturnType<typeof open>> | undefined;
async function execute({ directory, address, key, bytes, update, revision, window }: PageRequest) {
    if (pool) await pool.unpauseVfs();
    else pool = await open(directory);
    try {
        const db = new pool.OpfsSAHPoolDb("/ledger.sqlite3");
        try {
            db.exec(`DROP TABLE IF EXISTS pages;
                CREATE TABLE IF NOT EXISTS records (
                  address TEXT NOT NULL, slot INTEGER NOT NULL,
                  ciphertext BLOB NOT NULL, PRIMARY KEY(address,slot)
                ) WITHOUT ROWID`);
            const header = db.selectValue(
                "SELECT ciphertext FROM records WHERE address=? AND slot=-1",
                [address],
            );
            const manifest = header instanceof Uint8Array ? header : undefined;
            async function tablePage() {
                const context = new TextEncoder().encode(`table-v1:${revision}`);
                if (bytes) {
                    const payload = await seal(key, context, bytes);
                    db.exec({
                        sql: "INSERT OR REPLACE INTO records VALUES (?,-1,?)",
                        bind: [address, payload],
                    });
                    return;
                }
                if (!manifest) return;
                const data = await decrypt(key, context, manifest).catch(() => undefined);
                return data ? { data, revision } : undefined;
            }

            if (window === "table") {
                return await tablePage();
            }
            if (window && manifest)
                return await openWindow(key, manifest, revision, window, (slot) =>
                    db.selectValue("SELECT ciphertext FROM records WHERE address=? AND slot=?", [
                        address,
                        slot,
                    ]),
                );
            if (bytes) {
                const previous = update ? manifest : undefined;
                const batch = await sealRecords(key, bytes, previous, revision);
                db.transaction(() => {
                    if (!previous)
                        db.exec({ sql: "DELETE FROM records WHERE address=?", bind: [address] });
                    for (const slot of batch.removed)
                        db.exec({
                            sql: "DELETE FROM records WHERE address=? AND slot=?",
                            bind: [address, slot],
                        });
                    const stmt = db.prepare("INSERT OR REPLACE INTO records VALUES (?,?,?)");
                    try {
                        for (const [slot, record] of batch.changed)
                            stmt.bind([address, slot, record]).stepReset();
                        stmt.bind([address, -1, batch.manifest]).stepReset();
                    } finally {
                        stmt.finalize();
                    }
                });
                return;
            }
            if (!manifest) return;
            const rows = db.selectArrays(
                "SELECT slot,ciphertext FROM records WHERE address=? AND slot>=0 LIMIT 5002",
                [address],
            );
            function checkedRecords() {
                const records = new Map<number, Uint8Array>();
                for (const [slot, value] of rows) {
                    if (typeof slot !== "number" || !(value instanceof Uint8Array))
                        throw new Error("Invalid SQLite ledger record");
                    records.set(slot, value);
                }
                return records;
            }
            const records = checkedRecords();
            return await openRecords(key, manifest, records);
        } finally {
            db.close();
        }
    } finally {
        pool.pauseVfs();
    }
}
self.onmessage = (event: MessageEvent<PageRequest>) => {
    void execute(event.data)
        .then((data) => self.postMessage(data, { transfer: data ? [data.data] : [] }))
        .catch(() => self.postMessage(null));
};
