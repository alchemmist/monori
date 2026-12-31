// Only a fresh document may reconnect to a real account after opening the demo.
let demo = false;
export function isolateDemo() {
    demo = true;
}
const calls = new Map();
let next = 0;
const bridge = window.MonoriNative;
if (bridge)
    bridge.onmessage = ({ data }) => {
        const response = JSON.parse(data);
        const call = calls.get(response.id);
        if (!call) return;
        calls.delete(response.id);
        if (response.error) call.reject(new Error(response.error));
        else call.resolve(response);
    };
export function native(action, args = {}) {
    if (demo && action !== "export" && !(action === "update" && args.op === "status"))
        return Promise.reject(new Error("Demo is offline."));
    return new Promise((resolve, reject) => {
        if (!bridge) return reject(new Error("Update Android System WebView and restart Monori."));
        const id = ++next;
        calls.set(id, { resolve, reject });
        bridge.postMessage(JSON.stringify({ id, action, ...args }));
    });
}
const values = new Map();
values.set("monori.newYearDecorations", "false");
globalThis.monoriMemory = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem(key) {
        if (key === "monori_token" && values.has(key)) {
            values.clear();
            void native("logout").finally(() => location.replace("/"));
        } else values.delete(key);
    },
    clear: () => values.clear(),
};
const local = window.fetch.bind(window);
window.fetch = async (input, options) => {
    const request = new Request(input, options);
    const { origin, pathname, search } = new URL(request.url);
    if (request.url.startsWith("blob:") && origin === location.origin) return local(input, options);
    if (origin !== location.origin) throw new Error("External requests are blocked.");
    if (!pathname.startsWith("/api/")) return local(input, options);
    const { method, signal } = request;
    signal.throwIfAborted();
    const body = request.body
        ? await new Promise((resolve, reject) => {
              const reader = new FileReader();
              reader.onload = () => resolve(reader.result.split(",")[1]);
              reader.onerror = reject;
              request.blob().then((blob) => reader.readAsDataURL(blob), reject);
          })
        : null;
    signal.throwIfAborted();
    const result = await native("request", {
        path: pathname + search,
        method,
        headers: Object.fromEntries(request.headers),
        body,
    });
    signal.throwIfAborted();
    const bytes = result.body ? Uint8Array.from(atob(result.body), (c) => c.charCodeAt(0)) : null;
    const response = new Response(bytes, { status: result.status, headers: result.headers });
    Object.defineProperty(response, "url", { value: request.url });
    return response;
};

window.monoriBack = () => {
    const modal = Array.from(document.querySelectorAll("dialog[open]")).at(-1);
    if (modal) {
        if (modal.dispatchEvent(new Event("cancel", { cancelable: true }))) modal.close();
        return true;
    }
    const overlay = document.querySelector("[role=dialog]");
    if (overlay) {
        (document.activeElement ?? overlay).dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true }),
        );
        return true;
    }
    const back = document.querySelector(".door [data-back]");
    if (back) {
        back.click();
        return true;
    }
    return false;
};
