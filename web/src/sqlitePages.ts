const directory = "monori-encrypted-ledger-v1";
let worker: Worker | undefined;
export interface PageRequest {
    directory: string;
    address: string;
    bytes?: Uint8Array;
}

// One outstanding operation across tabs. The worker closes the database and
// releases every synchronous file handle before acknowledging a request.
export function sqlitePage(address: string, current: () => boolean, bytes?: Uint8Array) {
    return navigator.locks.request(directory, async () => {
        if (!current()) return;
        worker ??= new Worker(new URL("./sqlitePages.worker.ts", import.meta.url), {
            type: "module",
        });
        const client = worker;
        try {
            return await new Promise<ArrayBuffer | undefined>((resolve, reject) => {
                const fail = () => reject(new Error("Ledger storage unavailable"));
                const timeout = setTimeout(fail, 5000);
                client.onerror = client.onmessageerror = () => {
                    clearTimeout(timeout);
                    fail();
                };
                client.onmessage = (event: MessageEvent<ArrayBuffer | null | undefined>) => {
                    clearTimeout(timeout);
                    if (event.data === null) fail();
                    else resolve(event.data);
                };
                const request: PageRequest = { directory, address, ...(bytes ? { bytes } : {}) };
                client.postMessage(request);
            });
        } catch (error) {
            client.terminate();
            worker = undefined;
            throw error;
        }
    });
}

export async function forgetSqlitePages() {
    if (!("locks" in navigator) || !("storage" in navigator)) return;
    await navigator.locks.request(directory, async () => {
        worker?.terminate();
        worker = undefined;
        const root = await navigator.storage.getDirectory();
        await root.removeEntry(directory, { recursive: true });
    });
}
