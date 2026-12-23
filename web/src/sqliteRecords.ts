import init, { LedgerPage } from "../mfk/mfk_wasm.js";

// Rust emits [wire end: u32, id: i64, SHA-256: 32 bytes] for each record.
// Replace the transient end with the stable SQLite slot before sealing the
// ordered directory. Neither transaction IDs nor fingerprints go to disk in clear.
const stride = 44;
const directoryContext = new TextEncoder().encode("monori-directory-v1");
type Bytes = Uint8Array<ArrayBuffer>;

async function seal(key: CryptoKey, additionalData: Bytes, bytes: Bytes) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ciphertext = await crypto.subtle.encrypt(
        { name: "AES-GCM", iv, additionalData },
        key,
        bytes,
    );
    const record = new Uint8Array(12 + ciphertext.byteLength);
    record.set(iv);
    record.set(new Uint8Array(ciphertext), 12);
    return record;
}
function open(key: CryptoKey, additionalData: Bytes, bytes: Uint8Array) {
    return crypto.subtle.decrypt(
        { name: "AES-GCM", iv: bytes.slice(0, 12), additionalData },
        key,
        bytes.slice(12),
    );
}

export async function directory(key: CryptoKey, encrypted: Uint8Array) {
    const bytes = await open(key, directoryContext, encrypted);
    const view = new DataView(bytes);
    const index = new Map<bigint, { slot: number; context: Bytes }>();
    for (let i = 0; i < bytes.byteLength; i += stride) {
        index.set(view.getBigInt64(i + 4, true), {
            slot: view.getUint32(i, true),
            context: new Uint8Array(bytes, i, stride),
        });
    }
    return index;
}

export async function sealRecords(key: CryptoKey, packet: Bytes, previous?: Uint8Array) {
    await init();
    const layout = LedgerPage.record_layout(packet).slice();
    const view = new DataView(layout.buffer);
    const old = previous
        ? await directory(key, previous)
        : new Map<bigint, { slot: number; context: Bytes }>();
    const occupied = new Set(Array.from(old.values(), (v) => v.slot));
    const changed = new Map<number, Bytes>();
    const changes: Promise<void>[] = [];
    const seen = new Set<bigint>();
    let next = 0,
        start = 0;
    for (let i = 0; i < layout.length; i += stride) {
        const end = view.getUint32(i, true);
        const id = view.getBigInt64(i + 4, true);
        if (seen.has(id)) throw new Error("Duplicate ledger identity");
        seen.add(id);
        const prior = old.get(id);
        old.delete(id);
        while (occupied.has(next)) next++;
        const slot = prior?.slot ?? next++;
        view.setUint32(i, slot, true);
        const context = layout.subarray(i, i + stride);
        if (!prior || !context.every((value, n) => prior.context[n] === value)) {
            changes.push(
                seal(key, context, packet.subarray(start, end)).then((record) => {
                    changed.set(slot, record);
                }),
            );
        }
        start = end;
    }
    await Promise.all(changes);
    const manifest = await seal(key, directoryContext, layout);
    return { manifest, changed, removed: Array.from(old.values(), (entry) => entry.slot) };
}

export async function openRecords(
    key: CryptoKey,
    manifest: Uint8Array,
    records: Map<number, Uint8Array>,
) {
    try {
        const order = await directory(key, manifest);
        const chunks = await Promise.all(
            Array.from(order.values(), ({ slot, context }) =>
                open(key, context, records.get(slot)!),
            ),
        );
        const packet = new Uint8Array(chunks.reduce((n, chunk) => n + chunk.byteLength, 0));
        let offset = 0;
        for (const chunk of chunks) {
            packet.set(new Uint8Array(chunk), offset);
            offset += chunk.byteLength;
        }
        return packet.buffer;
    } catch {
        return undefined;
    }
}
