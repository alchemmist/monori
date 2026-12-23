import init from "@sqlite.org/sqlite-wasm";
import type { PageRequest } from "./sqlitePages.js";

async function open(directory: string) {
    const sqlite = await init();
    return sqlite.installOpfsSAHPoolVfs({ directory, initialCapacity: 3 });
}
let pool: Awaited<ReturnType<typeof open>> | undefined;
async function execute({ directory, address, bytes }: PageRequest) {
    if (pool) await pool.unpauseVfs();
    else pool = await open(directory);
    try {
        const db = new pool.OpfsSAHPoolDb("/ledger.sqlite3");
        try {
            db.exec(
                "CREATE TABLE IF NOT EXISTS pages (address TEXT PRIMARY KEY, ciphertext BLOB NOT NULL) WITHOUT ROWID",
            );
            if (bytes) {
                db.exec({
                    sql: "INSERT OR REPLACE INTO pages VALUES (?,?)",
                    bind: [address, bytes],
                });
                return;
            }
            const value = db.selectValue("SELECT ciphertext FROM pages WHERE address=?", [address]);
            return value instanceof Uint8Array ? value.slice().buffer : undefined;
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
