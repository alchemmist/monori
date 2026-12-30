import { sessionToken } from "./demo/session.js";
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
export async function ledgerCache(url: string, token: string | null, expected?: string) {
    if (token == null || token === "" || token.startsWith("demo.")) return;
    const epoch = generation;
    try {
        const sqlite = localStorage.getItem("monori_ledger_storage") === "sqlite";
        const cache = sqlite ? undefined : await caches.open(name);
        const { current, key, address } = await credentials(url, token, epoch, sqlite);
        let update = false;
        const save = async (data: ArrayBuffer, revision: string | null = null) => {
            if (!cache) {
                await sqlitePage(
                    address,
                    current,
                    key,
                    new Uint8Array(data.slice(0)),
                    update,
                    revision,
                );
                return;
            }
            const iv = crypto.getRandomValues(new Uint8Array(12));
            const encrypted = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, data);
            if (current()) await cache.put(address, new Response(new Blob([iv, encrypted])));
        };
        async function cachedPage() {
            const stored = await sqlitePage(address, current, key);
            if (stored && expected !== undefined && stored.revision === expected && current())
                return { save, data: stored.data, verified: expected };
            const data = stored?.data;
            update = data !== undefined;
            return data ? { save, data, etag: await pageTag(data) } : { save };
        }

        if (!cache) {
            return await cachedPage();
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

async function credentials(url: string, token: string, epoch: number, sqlite: boolean) {
    const current = () => generation === epoch && sessionToken() === token;
    const material = await crypto.subtle.importKey("raw", encoder.encode(token), "HKDF", false, [
        "deriveKey",
    ]);
    const key = await crypto.subtle.deriveKey(
        {
            name: "HKDF",
            hash: "SHA-256",
            salt: encoder.encode(sqlite ? "monori-sqlite-rows-v3" : name),
            info: encoder.encode(url),
        },
        material,
        { name: "AES-GCM", length: 256 },
        false,
        ["encrypt", "decrypt"],
    );
    const address = `/__monori_cache__/ledger${url}`;
    return { current, key, address };
}
export async function localWindow(
    token: string,
    revision: string,
    url: string,
    window: "table" | number[],
    bytes?: Uint8Array<ArrayBuffer>,
) {
    const { current, key, address } = await credentials(url, token, generation, true);
    const reply = await sqlitePage(address, current, key, bytes, false, revision, window);
    return current() ? reply?.data : undefined;
}

// Probe at most one subsequent SQLite address while the current network
// request is in flight. Otherwise each read waits behind the previous write.
const ahead = new WeakMap<
    object,
    {
        url: string;
        token: string | null;
        revision: string;
        epoch: number;
        read: ReturnType<typeof ledgerCache>;
    }
>();
export function pageCache(
    url: string,
    token: string | null,
    revision?: string,
    owner?: object,
    next?: string,
) {
    if (
        !owner ||
        revision === undefined ||
        localStorage.getItem("monori_ledger_storage") !== "sqlite"
    )
        return ledgerCache(url, token, revision);
    const queued = ahead.get(owner);
    ahead.delete(owner);
    const read =
        queued?.url === url &&
        queued.token === token &&
        queued.revision === revision &&
        queued.epoch === generation
            ? queued.read
            : ledgerCache(url, token, revision);
    if (next !== undefined)
        ahead.set(owner, {
            url: next,
            token,
            revision,
            epoch: generation,
            read: ledgerCache(next, token, revision),
        });
    return read;
}
