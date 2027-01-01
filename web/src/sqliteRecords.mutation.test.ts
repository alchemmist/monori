import { webcrypto } from "node:crypto";
import { Blob } from "node:buffer";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { openRecords, openWindow, sealRecords } from "./sqliteRecords.js";

const original = Uint8Array.from(
    atob(
        "TUZLTAFkAgQKMjAyNi0wMi0wMWQG0KfQsNC5AAAGbWFudWFsAAABCgIAAQIBA2FiYwADUlVCBDEyMzQBE2h0dHBzOi8vZXhhbXBsZS5vcmcAAAIKMjAyNi0wMi0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAAIAAAABBAAAAAEGAQNhYmMK9QEAAQEyZA==",
    ),
    (c) => c.charCodeAt(0),
);
let key: CryptoKey;
beforeEach(async () => {
    vi.stubGlobal("crypto", webcrypto);
    vi.stubGlobal("Blob", Blob);
    key = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, [
        "encrypt",
        "decrypt",
    ]);
});
afterEach(() => vi.unstubAllGlobals());

it("allocates a fresh slot for a replacement identity and preserves unchanged row bytes", async () => {
    const base = await sealRecords(key, original);
    const updated = original.slice();
    updated[7] = 6; // First row's zigzag-encoded id changes from 2 to 3.
    const edit = await sealRecords(key, updated, base.manifest, "1");
    expect(edit.removed).toEqual([1]);
    expect([...edit.changed.keys()]).toEqual([3]);
    const stored = new Map([...base.changed, ...edit.changed]);
    stored.delete(1);
    expect(await openRecords(key, edit.manifest, stored)).toEqual({
        revision: "1",
        data: updated.buffer,
    });
    const rows = await openWindow(key, edit.manifest, "1", [3, 1], (slot) => stored.get(slot));
    expect(rows?.data).toEqual(updated.slice(7).buffer);
});

it("distinguishes unindexed identities from absent rows and treats a damaged page as a miss", async () => {
    const { manifest, changed } = await sealRecords(key, original, undefined, "0");
    await expect(openWindow(key, manifest, "0", [9], (slot) => changed.get(slot))).rejects.toThrow(
        "Ledger row not indexed",
    );
    await expect(openWindow(key, manifest, "0", [2], () => null)).rejects.toThrow(
        "Ledger row missing",
    );
    changed.delete(1);
    expect(await openRecords(key, manifest, changed)).toBeUndefined();
});

it("round trips the largest signed revision and rejects noncanonical decimal forms", async () => {
    const max = "9223372036854775807";
    const { manifest, changed } = await sealRecords(key, original, undefined, max);
    expect((await openRecords(key, manifest, changed))?.revision).toBe(max);
    for (const invalid of ["00", "+1", "1 ", "-1", "01", "9223372036854775808"])
        await expect(sealRecords(key, original, undefined, invalid)).rejects.toThrow(
            "Invalid ledger revision",
        );
});
