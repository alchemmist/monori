export interface Patch {
    base: ArrayBuffer;
    delta: ArrayBuffer;
    target: string | null;
}

export async function pageTag(data: ArrayBuffer) {
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
    return `W/"${Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("")}"`;
}

export async function reconstruct(patch: Patch) {
    const worker = new Worker(new URL("./ledger.worker.ts", import.meta.url), { type: "module" });
    try {
        return await new Promise<ArrayBuffer>((resolve, reject) => {
            worker.onerror = () => reject(new Error("Ledger worker failed"));
            worker.onmessage = (event: MessageEvent<ArrayBuffer | null>) => {
                if (event.data === null) reject(new Error("Invalid ledger delta"));
                else resolve(event.data);
            };
            worker.postMessage(patch, [patch.base, patch.delta]);
        });
    } finally {
        worker.terminate();
    }
}
