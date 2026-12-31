import "./ios.css";

// The review build has no real account adapter. Never fall back to browser storage.
const values = new Map<string, string>();
Object.assign(globalThis, {
    monoriMemory: {
        getItem: (key: string) => values.get(key) ?? null,
        setItem: (key: string, value: string) => values.set(key, String(value)),
        removeItem: (key: string) => values.delete(key),
        clear: () => values.clear(),
    },
});
export const capabilities = { accounts: false } as const;
export function isolateDemo() {
    values.clear();
}
export async function native(): Promise<never> {
    throw new Error("Unavailable in the offline build.");
}
const local = window.fetch.bind(window);
window.fetch = async (input, options) => {
    const request = new Request(input, options);
    const url = new URL(request.url);
    if (
        url.protocol === "tauri:" &&
        url.host === "localhost" &&
        !url.pathname.startsWith("/api/")
    ) {
        return local(request);
    }
    throw new Error("Demo is offline.");
};
