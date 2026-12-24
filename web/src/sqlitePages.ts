const directory = "monori-encrypted-ledger-v1";
let worker: Worker | undefined;
export interface PageRequest {
    directory: string;
    address: string;
    key: CryptoKey;
    update: boolean;
    revision: string | null;
    bytes?: Uint8Array<ArrayBuffer>;
    window?: "table" | number[];
}

// One outstanding operation across tabs. The worker closes the database and
// releases every synchronous file handle before acknowledging a request.
export function sqlitePage(
    address: string,
    current: () => boolean,
    key: CryptoKey,
    bytes?: Uint8Array<ArrayBuffer>,
    update = false,
    revision: string | null = null,
    window?: PageRequest["window"],
) {
    return navigator.locks.request(directory, async () => {
        if (!current()) return;
        worker ??= new Worker(new URL("./sqlitePages.worker.ts", import.meta.url), {
            type: "module",
        });
        const client = worker;
        type Reply = { data: ArrayBuffer; revision: string | null };
        try {
            return await new Promise<Reply | undefined>((resolve, reject) => {
                const fail = () => reject(new Error("Ledger storage unavailable"));
                const timeout = setTimeout(fail, 5000);
                client.onerror = client.onmessageerror = () => {
                    clearTimeout(timeout);
                    fail();
                };
                client.onmessage = (event: MessageEvent<Reply | null | undefined>) => {
                    clearTimeout(timeout);
                    if (event.data === null) fail();
                    else resolve(event.data);
                };
                const request: PageRequest = {
                    directory,
                    address,
                    key,
                    update,
                    revision,
                    ...(bytes ? { bytes } : {}),
                    ...(window !== undefined ? { window } : {}),
                };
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
