import { expect, it, vi } from "vitest";
import type { PageRequest } from "./sqlitePages.js";
const { pauseVfs, unpauseVfs, close, exec, selectValue } = vi.hoisted(() => ({
    pauseVfs: vi.fn(),
    unpauseVfs: vi.fn(),
    close: vi.fn(),
    exec: vi.fn(),
    selectValue: vi.fn(),
}));
vi.mock("@sqlite.org/sqlite-wasm", () => ({
    default: async () => ({
        installOpfsSAHPoolVfs: async () => ({
            pauseVfs,
            unpauseVfs,
            OpfsSAHPoolDb: class {
                close = close;
                exec = exec;
                selectValue = selectValue;
            },
        }),
    }),
}));
it("releases SQLite handles before returning a hit, miss, write or error", async () => {
    const postMessage = vi.fn<(value: unknown) => void>();
    const scope = { postMessage, onmessage: vi.fn<(e: { data: PageRequest }) => void>() };
    vi.stubGlobal("self", scope);
    try {
        await import("./sqlitePages.worker.js");
        const data = { address: "a", directory: "test" };
        const bytes = new Uint8Array([1, 2]);
        selectValue
            .mockReturnValueOnce(undefined)
            .mockReturnValueOnce(bytes)
            .mockImplementationOnce(() => {
                throw new Error("IO");
            });
        for (const [i, request] of [data, { ...data, bytes }, data, data].entries()) {
            scope.onmessage({ data: request });
            await vi.waitFor(() => expect(postMessage).toHaveBeenCalledTimes(i + 1));
            expect(close).toHaveBeenCalledTimes(i + 1);
            expect(pauseVfs).toHaveBeenCalledTimes(i + 1);
        }
        expect(unpauseVfs).toHaveBeenCalledTimes(3);
        expect(postMessage.mock.calls.map((args) => args[0])).toEqual([
            undefined,
            undefined,
            bytes.buffer,
            null,
        ]);
    } finally {
        vi.unstubAllGlobals();
    }
});
