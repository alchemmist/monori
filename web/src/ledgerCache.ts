const name = "monori-ledger-v1";
const encoder = new TextEncoder();
let generation = 0;

export function forgetLedger() {
    generation++;
    if (typeof caches !== "undefined") void caches.delete(name).catch(() => false);
}

// Only the ciphertext and nonce are durable. Bind each entry to the exact
// paging request. A cached page is never returned without server validation.
export async function ledgerCache(url: string, token: string | null) {
    if (token == null || token === "" || typeof caches === "undefined") return;
    const epoch = generation;
    try {
        const cache = await caches.open(name);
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
                salt: encoder.encode(name),
                info: encoder.encode(url),
            },
            material,
            { name: "AES-GCM", length: 256 },
            false,
            ["encrypt", "decrypt"],
        );
        const address = `/__monori_cache__/ledger${url}`;
        const save = async (data: ArrayBuffer) => {
            const iv = crypto.getRandomValues(new Uint8Array(12));
            const encrypted = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, data);
            if (generation === epoch && localStorage.getItem("monori_token") === token)
                await cache.put(address, new Response(new Blob([iv, encrypted])));
        };
        const stored = await cache.match(address);
        if (stored) {
            const payload = await stored.arrayBuffer();
            const data = await crypto.subtle
                .decrypt({ name: "AES-GCM", iv: payload.slice(0, 12) }, key, payload.slice(12))
                .catch(() => null);
            if (data) {
                const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
                const etag = `W/"${Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("")}"`;
                return { save, data, etag };
            }
        }
        return { save };
    } catch {
        return;
    }
}
