declare global {
    interface Window {
        __TAURI_INTERNALS__: {
            invoke(command: "ios_call", args: { payload: string }): Promise<string>;
        };
    }
}

type HeadersMap = Record<string, string>;
type Inputs = {
    connect: { address: string };
    login: { email: string; password: string; register: boolean };
    request: { path: string; method: string; headers: HeadersMap; body: string | null };
    export: { body: string };
};
type Handle = { token: string };
type Replies = {
    server: { server: string };
    connect: { server: string; enabled: boolean; ssoOnly: boolean };
    login: Handle;
    sso: Handle;
    cancel: object;
    biometrics: { available: boolean; saved: boolean };
    unlock: Handle;
    enroll: object;
    forget: object;
    enablePush: object;
    disablePush: object;
    request: { status: number; headers: HeadersMap; body?: string };
    export: object;
    logout: object;
    demo: object;
};

export const capabilities = {
    accounts: true,
    admin: false,
    linkSettings: false,
    resetOnFailedVerification: true,
} as const;
const values = new Map<string, string>();
const tokenKey = "monori_token";
let generation = 0;
let demo = false;
let signingOut = false;

function checkSession(epoch: number) {
    if (demo) throw new Error("Demo is offline.");
    if (signingOut || epoch !== generation) throw new Error("Session changed.");
}

export async function native<A extends keyof Replies>(
    action: A,
    ...[args]: A extends keyof Inputs ? [Inputs[A]] : []
): Promise<Replies[A]> {
    checkSession(generation);
    if (["connect", "login", "unlock", "sso", "cancel", "logout", "demo"].includes(action)) {
        generation++;
        values.clear();
    }
    if (action === "demo") demo = true;
    if (action === "logout") signingOut = true;
    const epoch = generation;
    let reply: unknown;
    try {
        const payload = JSON.stringify({ ...args, action });
        reply = JSON.parse(await window.__TAURI_INTERNALS__.invoke("ios_call", { payload }));
    } catch {
        // Never render raw IPC errors or JSON parser excerpts on the sign-in screen.
        throw new Error("Could not reach the iOS app.");
    }
    if (epoch !== generation) throw new Error("Session changed.");
    const invalid = "Invalid iOS response.";
    if (!reply || typeof reply !== "object" || Array.isArray(reply)) throw new Error(invalid);
    if ("error" in reply) throw new Error(typeof reply.error === "string" ? reply.error : invalid);
    // Response would otherwise default a missing status to a successful write.
    if (action === "request" && !("status" in reply && Number.isInteger(reply.status)))
        throw new Error(invalid);
    if (
        ["login", "unlock", "sso"].includes(action) &&
        !("token" in reply && typeof reply.token === "string" && reply.token)
    )
        throw new Error(invalid);
    return reply as Replies[A];
}

// A fresh document is the only way out, even if the native acknowledgement is lost.
export function isolateDemo() {
    if (!demo) void native("demo").catch(() => {});
}

const memory = {
    getItem: (key: string) => values.get(key) ?? null,
    setItem(key: string, value: string) {
        if (key === tokenKey) {
            if (demo || signingOut) return;
            if (values.get(key) !== value) generation++;
        }
        values.set(key, String(value));
    },
    removeItem(key: string) {
        if (key !== tokenKey || !values.has(key)) return values.delete(key);
        const reload = () => window.location.replace("/");
        void native("logout").then(reload, reload);
    },
    clear() {
        memory.removeItem(tokenKey);
        values.clear();
    },
};
Object.assign(globalThis, { monoriMemory: memory });

function encode(bytes: Uint8Array) {
    // Avoid spreading a whole workbook onto the stack. Only pad the final base64 chunk.
    let body = "";
    const chunk = 3 * 8192;
    for (let i = 0; i < bytes.length; i += chunk) {
        body += btoa(String.fromCharCode(...bytes.subarray(i, i + chunk)));
    }
    return body || null;
}

function decode(body: string) {
    const binary = atob(body);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < bytes.length; i++) bytes[i] = binary.charCodeAt(i);
    return bytes;
}

const local = window.fetch.bind(window);
window.fetch = async (input, options) => {
    const request = new Request(input, options);
    const { method, signal, headers } = request;
    // Tauri 2 itself uses fetch for the command transport on iOS.
    if (
        request.url === "ipc://localhost/ios_call" &&
        method === "POST" &&
        headers.has("tauri-invoke-key")
    ) {
        return local(request);
    }
    const url = new URL(request.url);
    if (url.protocol !== "tauri:" || url.host !== "localhost")
        throw new Error("External requests are blocked.");
    if (!url.pathname.startsWith("/api/")) return local(request);

    const epoch = generation;
    checkSession(epoch);
    signal.throwIfAborted();
    const body =
        method === "GET" || method === "HEAD"
            ? null
            : encode(new Uint8Array(await request.arrayBuffer()));
    checkSession(epoch);
    signal.throwIfAborted();
    // Tauri may replay an IPC envelope over its fallback channel. Identify the
    // operation before invoking it, not after native dispatch.
    if (method !== "GET" && method !== "HEAD") headers.set("idempotency-key", crypto.randomUUID());
    const result = await native("request", {
        path: url.pathname + url.search,
        method,
        headers: Object.fromEntries(headers),
        body,
    });
    checkSession(epoch);
    if (
        result.status === 401 &&
        headers.get("authorization") === `Bearer ${values.get(tokenKey)}`
    ) {
        memory.removeItem(tokenKey);
    }
    signal.throwIfAborted();
    if (result.status === 200 && !result.body) throw new Error("Invalid iOS response.");
    const bytes = result.body ? decode(result.body) : null;
    const response = new Response(bytes, { status: result.status, headers: result.headers });
    Object.defineProperty(response, "url", { value: request.url });
    return response;
};
