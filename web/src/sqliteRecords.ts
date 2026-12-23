import init, { LedgerPage } from "../mfk/mfk_wasm.js";

// The random generation, record count and position are authenticated together.
// A different snapshot cannot supply an otherwise valid row at the same slot.
function context(generation: Uint8Array, count: number, slot: number) {
    const aad = new Uint8Array(24);
    aad.set(generation);
    const view = new DataView(aad.buffer);
    view.setUint32(16, count);
    view.setUint32(20, slot);
    return aad;
}

export async function sealRecords(key: CryptoKey, packet: Uint8Array<ArrayBuffer>) {
    await init();
    const ends = LedgerPage.record_ends(packet);
    const generation = crypto.getRandomValues(new Uint8Array(16));
    const records = await Promise.all(
        Array.from(ends, async (end, slot) => {
            const iv = crypto.getRandomValues(new Uint8Array(12));
            const additionalData = context(generation, ends.length, slot);
            const bytes = packet.subarray(ends[slot - 1] ?? 0, end);
            const sealed = await crypto.subtle.encrypt(
                { name: "AES-GCM", iv, additionalData },
                key,
                bytes,
            );
            const record = new Uint8Array(12 + sealed.byteLength);
            record.set(iv);
            record.set(new Uint8Array(sealed), 12);
            return record;
        }),
    );
    return { generation, records };
}

export async function openRecords(key: CryptoKey, generation: Uint8Array, records: Uint8Array[]) {
    try {
        const chunks = await Promise.all(
            records.map((record, slot) => {
                const additionalData = context(generation, records.length, slot);
                return crypto.subtle.decrypt(
                    { name: "AES-GCM", iv: record.slice(0, 12), additionalData },
                    key,
                    record.slice(12),
                );
            }),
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
