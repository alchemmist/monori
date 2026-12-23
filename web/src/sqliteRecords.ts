import init, { LedgerPage } from "../mfk/mfk_wasm.js";

// Rust emits [wire end: u32, id: i64, SHA-256: 32 bytes] for each record.
// Replace the transient end with the stable SQLite slot before sealing the
// ordered directory. Neither transaction IDs nor fingerprints go to disk in clear.
const stride = 44;
const directoryContext = new TextEncoder().encode("monori-directory-v2");
type Bytes = Uint8Array<ArrayBuffer>;

export async function seal(key: CryptoKey, additionalData: Bytes, bytes: Bytes) {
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
export function open(key: CryptoKey, additionalData: Bytes, bytes: Uint8Array) {
    return crypto.subtle.decrypt(
        { name: "AES-GCM", iv: bytes.slice(0, 12), additionalData },
        key,
        bytes.slice(12),
    );
}

export async function directory(key: CryptoKey, encrypted: Uint8Array) {
    const bytes = await open(key, directoryContext, encrypted);
    const view = new DataView(bytes);
    const revision = view.getBigUint64(0, true);
    const index = new Map<bigint, { slot: number; context: Bytes }>();
    for (let i = 8; i < bytes.byteLength; i += stride) {
        index.set(view.getBigInt64(i + 4, true), {
            slot: view.getUint32(i, true),
            context: new Uint8Array(bytes, i, stride),
        });
    }
    return { index, revision: revision === 0n ? null : String(revision - 1n) };
}

export async function sealRecords(
    key: CryptoKey,
    packet: Bytes,
    previous?: Uint8Array,
    revision: string | null = null,
) {
    await init();
    const layout = LedgerPage.record_layout(packet).slice();
    const view = new DataView(layout.buffer);
    const old = previous
        ? (await directory(key, previous)).index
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
    const packed = new Uint8Array(layout.length + 8);
    // Zero denotes a legacy response without a durable revision. Avoid JS number conversion.
    if (revision !== null) {
        if (!/^(0|[1-9]\d{0,18})$/.test(revision) || BigInt(revision) > 0x7fffffffffffffffn)
            throw new Error("Invalid ledger revision");
        new DataView(packed.buffer).setBigUint64(0, BigInt(revision) + 1n, true);
    }
    packed.set(layout, 8);
    const manifest = await seal(key, directoryContext, packed);
    return { manifest, changed, removed: Array.from(old.values(), (entry) => entry.slot) };
}

export async function openRecords(
    key: CryptoKey,
    manifest: Uint8Array,
    records: Map<number, Uint8Array>,
) {
    try {
        const { index: order, revision } = await directory(key, manifest);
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
        return { data: packet.buffer, revision };
    } catch {
        return undefined;
    }
}

export async function openWindow(
    key: CryptoKey,
    manifest: Uint8Array,
    revision: string | null,
    ids: number[],
    fetch: (slot: number) => unknown,
) {
    const view = await directory(key, manifest);
    if (view.revision !== revision) return;
    const chunks = await Promise.all(
        ids.map((id) => {
            const entry = view.index.get(BigInt(id));
            if (!entry) throw new Error("Ledger row not indexed");
            const value = fetch(entry.slot);
            if (!(value instanceof Uint8Array)) throw new Error("Ledger row missing");
            return open(key, entry.context, value);
        }),
    );
    return { revision, data: await new Blob(chunks).arrayBuffer() };
}
