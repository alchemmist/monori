import { sqlitePage, forgetSqlitePages } from "./sqlitePages.js";
import { pageTag } from "./ledgerDelta.js";
const name = "monori-ledger-v1";
const encoder = new TextEncoder();
let generation = 0;

export function forgetLedger() {
    generation++;
    void forgetSqlitePages().catch(() => undefined);
    if (typeof caches !== "undefined") void caches.delete(name).catch(() => false);
}

// Only the ciphertext and nonce are durable. Bind each entry to the exact
// paging request. A cached page is never returned without server validation.
export async function ledgerCache(url: string, token: string | null) {
    if (token == null || token === "") return;
    const epoch = generation;
    try {
        const sqlite = localStorage.getItem("monori_ledger_storage") === "sqlite";
        const cache = sqlite ? undefined : await caches.open(name);
        const current = () =>
            generation === epoch && localStorage.getItem("monori_token") === token;
        const material = await crypto.subtle.importKey(
            "raw",
            encoder.encode(token),
            "HKDF",
            false,
            ["deriveKey"],
        );
        const key = await crypto.subtle.deriveKey(
            {
                name: "HKDF",
                hash: "SHA-256",
                salt: encoder.encode(sqlite ? "monori-sqlite-rows-v2" : name),
                info: encoder.encode(url),
            },
            material,
            { name: "AES-GCM", length: 256 },
            false,
            ["encrypt", "decrypt"],
        );
        const address = `/__monori_cache__/ledger${url}`;
        let update = false;
        const save = async (data: ArrayBuffer) => {
            if (!cache) {
                await sqlitePage(address, current, key, new Uint8Array(data), update);
                return;
            }
            const iv = crypto.getRandomValues(new Uint8Array(12));
            const encrypted = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, data);
            if (current()) await cache.put(address, new Response(new Blob([iv, encrypted])));
        };
        if (!cache) {
            const data = await sqlitePage(address, current, key);
            update = data !== undefined;
            return data ? { save, data, etag: await pageTag(data) } : { save };
        }
        const payload = await (await cache.match(address))?.arrayBuffer();
        if (payload) {
            const data = await crypto.subtle
                .decrypt({ name: "AES-GCM", iv: payload.slice(0, 12) }, key, payload.slice(12))
                .catch(() => null);
            if (data) {
                const etag = await pageTag(data);
                return { save, data, etag };
            }
        }
        return { save };
    } catch {
        return;
    }
}
