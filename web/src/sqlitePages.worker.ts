import init from "@sqlite.org/sqlite-wasm";
import type { PageRequest } from "./sqlitePages.js";
import { sealRecords, openRecords } from "./sqliteRecords.js";

async function open(directory: string) {
    const sqlite = await init();
    return sqlite.installOpfsSAHPoolVfs({ directory, initialCapacity: 3 });
}
let pool: Awaited<ReturnType<typeof open>> | undefined;
async function execute({ directory, address, key, bytes }: PageRequest) {
    const batch = bytes ? await sealRecords(key, bytes) : undefined;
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
            if (batch) {
                db.transaction(() => {
                    db.exec({ sql: "DELETE FROM records WHERE address=?", bind: [address] });
                    const stmt = db.prepare("INSERT INTO records VALUES (?,?,?)");
                    try {
                        stmt.bind([address, -1, batch.generation]).stepReset();
                        for (const [slot, record] of batch.records.entries())
                            stmt.bind([address, slot, record]).stepReset();
                    } finally {
                        stmt.finalize();
                    }
                });
                return;
            }
            const rows = db.selectArrays(
                "SELECT ciphertext FROM records WHERE address=? ORDER BY slot LIMIT 5003",
                [address],
            );
            const generation = rows.shift()?.[0];
            if (
                !(generation instanceof Uint8Array) ||
                generation.length !== 16 ||
                !rows.length ||
                rows.length > 5001
            )
                return;
            const records = rows.map(([value]) => {
                if (!(value instanceof Uint8Array)) throw new Error("Invalid SQLite ledger record");
                return value;
            });
            return await openRecords(key, generation, records);
        } finally {
            db.close();
        }
    } finally {
        pool.pauseVfs();
    }
}
self.onmessage = (event: MessageEvent<PageRequest>) => {
    void execute(event.data)
        .then((data) => self.postMessage(data, { transfer: data ? [data] : [] }))
        .catch(() => self.postMessage(null));
};
