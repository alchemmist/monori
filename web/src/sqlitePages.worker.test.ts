import { webcrypto } from "node:crypto";
import { expect, it, vi } from "vitest";
import type { PageRequest } from "./sqlitePages.js";
const { pauseVfs, unpauseVfs, close, exec, selectArrays, finalize, stored } = vi.hoisted(() => ({
    pauseVfs: vi.fn(),
    unpauseVfs: vi.fn(),
    close: vi.fn(),
    exec: vi.fn(),
    selectArrays: vi.fn(),
    finalize: vi.fn(),
    stored: new Map<number, Uint8Array>(),
}));
vi.mock("@sqlite.org/sqlite-wasm", () => ({
    default: async () => ({
        installOpfsSAHPoolVfs: async () => ({
            pauseVfs,
            unpauseVfs,
            OpfsSAHPoolDb: class {
                close = close;
                exec = exec;
                selectArrays = selectArrays;
                selectValue(_sql: string, [, slot]: [string, number?]) {
                    return stored.get(slot ?? -1);
                }
                transaction(fn: () => void) {
                    fn();
                }
                prepare() {
                    return {
                        bind: ([, slot, record]: [string, number, Uint8Array]) => ({
                            stepReset: () => stored.set(slot, record),
                        }),
                        finalize,
                    };
                }
            },
        }),
    }),
}));
it("releases SQLite handles before returning a hit, miss, write or error", async () => {
    const postMessage = vi.fn<(value: unknown) => void>();
    const scope = { postMessage, onmessage: vi.fn<(e: { data: PageRequest }) => void>() };
    vi.stubGlobal("self", scope);
    vi.stubGlobal("crypto", webcrypto);
    try {
        await import("./sqlitePages.worker.js");
        const key = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, [
            "encrypt",
            "decrypt",
        ]);
        const data = {
            address: "a",
            directory: "test",
            key,
            update: false,
            revision: "9007199254740993",
        };
        const bytes = new Uint8Array([77, 70, 75, 76, 1, 0, 0]);
        const initial = Uint8Array.from(
            atob(
                "TUZLTAFkAgQKMjAyNi0wMi0wMWQG0KfQsNC5AAAGbWFudWFsAAABCgIAAQIBA2FiYwADUlVCBDEyMzQBE2h0dHBzOi8vZXhhbXBsZS5vcmcAAAIKMjAyNi0wMi0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAAIAAAABBAAAAAEGAQNhYmMK9QEAAQEyZA==",
            ),
            (c) => c.charCodeAt(0),
        );
        selectArrays
            .mockImplementationOnce(() => Array.from(stored.entries()))
            .mockImplementationOnce(() => [[new Uint8Array(16)], [null]]);
        async function send(data: PageRequest) {
            const count = postMessage.mock.calls.length;
            scope.onmessage({ data });
            await vi.waitFor(() => expect(postMessage).toHaveBeenCalledTimes(count + 1));
            return postMessage.mock.calls[count]![0];
        }
        stored.set(5, bytes);
        exec.mockImplementation((statement: string | { sql: string; bind: [string, number?] }) => {
            if (
                typeof statement === "string" ||
                statement.bind[0] !== "a" ||
                !statement.sql.startsWith("DELETE")
            )
                return;
            const slot = statement.bind[1];
            if (slot === undefined) stored.clear();
            else stored.delete(slot);
        });
        for (const [i, request] of [
            data,
            { ...data, bytes: initial },
            { ...data, bytes, update: true },
            data,
            data,
        ].entries()) {
            await send(request);
            expect(close).toHaveBeenCalledTimes(i + 1);
            expect(pauseVfs).toHaveBeenCalledTimes(i + 1);
        }
        expect(finalize).toHaveBeenCalledTimes(2);
        expect(stored.has(5)).toBe(false);
        expect(exec).toHaveBeenCalledWith({
            sql: "DELETE FROM records WHERE address=? AND slot=?",
            bind: ["a", 2],
        });
        expect(stored.get(0)).not.toEqual(bytes);
        expect(unpauseVfs).toHaveBeenCalledTimes(4);
        expect(postMessage.mock.calls.map((args) => args[0])).toEqual([
            undefined,
            undefined,
            undefined,
            { data: bytes.buffer, revision: "9007199254740993" },
            null,
        ]);
        // An update to the revision alone must keep the original encrypted rows.
        const original = stored.get(0);
        await send({ ...data, bytes, update: true, revision: "2" });
        expect(stored.get(0)).toBe(original);
        selectArrays
            .mockReturnValueOnce([["0", stored.get(0)]])
            .mockReturnValueOnce([[0, "bad blob"]]);
        expect(await send(data)).toBeNull();
        expect(await send(data)).toBeNull();
        await send({ ...data, bytes: initial });
        const window = { ...data, window: [1] };
        expect(await send(window)).toMatchObject({ revision: data.revision });
        expect(await send({ ...window, revision: "1" })).toBeUndefined();
        expect(await send({ ...window, window: [3] })).toBeNull();
        stored.delete(2);
        expect(await send(window)).toBeNull();
        stored.clear();
        const table = { ...data, window: "table" as const };
        expect(await send(table)).toBeUndefined();
        exec.mockImplementationOnce(() => undefined).mockImplementationOnce(
            ({ bind: [, bytes] }: { bind: [string, Uint8Array] }) => stored.set(-1, bytes),
        );
        await send({ ...table, bytes });
        expect(await send(table)).toEqual({ data: bytes.buffer, revision: data.revision });
        expect(await send({ ...table, revision: "3" })).toBeUndefined();
    } finally {
        vi.unstubAllGlobals();
    }
});
