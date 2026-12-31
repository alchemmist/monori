import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const origin = "tauri://localhost";
async function documentBridge(t) {
    const calls = [];
    const local = [];
    const redirects = [];
    globalThis.window = {
        location: { replace: (url) => redirects.push(url) },
        fetch: async (request) => {
            local.push(request.url);
            return new Response();
        },
        __TAURI_INTERNALS__: {
            invoke(command, { payload }) {
                assert.equal(command, "ios_call");
                const input = JSON.parse(payload);
                return new Promise((resolve, reject) => {
                    calls.push({ input, reply: (value) => resolve(JSON.stringify(value)), reject });
                });
            },
        },
    };
    const bridge = await import(`./native.ts?${encodeURIComponent(t.name)}`);
    return {
        ...bridge,
        calls,
        local,
        redirects,
        memory: globalThis.monoriMemory,
        fetch: window.fetch,
    };
}

test("account calls use the iOS JSON contract and discard superseded sign-ins", async (t) => {
    const { native, calls, capabilities } = await documentBridge(t);
    assert.equal(capabilities.accounts, true);
    const login = native("login", { email: "a@example.org", password: "test", register: false });
    const connect = native("connect", { address: "example.org" });
    assert.deepEqual(
        calls.map((c) => c.input),
        [
            { action: "login", email: "a@example.org", password: "test", register: false },
            { action: "connect", address: "example.org" },
        ],
    );
    const policy = { server: "https://example.org", enabled: false, ssoOnly: false };
    calls[1].reply(policy);
    calls[0].reply({ token: "old" });
    await assert.rejects(login, /session/i);
    assert.deepEqual(await connect, policy);
});

test("only bundled assets and Tauri command IPC stay local; no external or aborted requests", async (t) => {
    const { fetch, calls, local } = await documentBridge(t);
    await fetch(origin + "/assets/kernel.wasm");
    await fetch("ipc://localhost/ios_call", {
        method: "POST",
        headers: { "Tauri-Invoke-Key": "key" },
    });
    for (const url of [
        "https://example.org/api/me",
        "tauri://example.org/api/me",
        "ipc://localhost/other",
    ]) {
        await assert.rejects(fetch(url), /blocked/);
    }
    await assert.rejects(
        fetch(origin + "/api/transactions", { method: "POST", signal: AbortSignal.abort() }),
        { name: "AbortError" },
    );
    assert.deepEqual(local, [origin + "/assets/kernel.wasm", "ipc://localhost/ios_call"]);
    assert.equal(calls.length, 0);
    const controller = new AbortController();
    const pending = fetch(origin + "/api/snapshot", { signal: controller.signal });
    controller.abort();
    calls[0].reply({ status: 200 });
    await assert.rejects(pending, { name: "AbortError" });
});

test("concurrent requests preserve bytes, opaque handles, query, HTTP conflicts and 304", async (t) => {
    const { fetch, calls } = await documentBridge(t);
    const url = origin + "/api/transactions?offset=2";
    const bytes = new Uint8Array([0, 0, 255]);
    const write = fetch(url, {
        method: "POST",
        body: bytes,
        headers: { Authorization: "Bearer handle" },
    });
    const read = fetch(origin + "/api/changes");
    await new Promise(setImmediate);
    const post = calls.find((call) => call.input.method === "POST");
    const get = calls.find((call) => call.input.method === "GET");
    const key = post.input.headers["idempotency-key"];
    assert.match(key, /^[0-9a-f-]{36}$/);
    assert.deepEqual(post.input, {
        action: "request",
        method: "POST",
        path: "/api/transactions?offset=2",
        body: "AAD/",
        headers: { authorization: "Bearer handle", "idempotency-key": key },
    });
    assert.equal(get.input.body, null);
    get.reply({ status: 304, body: "", headers: { ETag: "v1" } });
    post.reply({ status: 409, body: "AAD/", headers: {} });
    assert.equal((await read).status, 304);
    assert.equal((await read).headers.get("etag"), "v1");
    assert.equal((await write).status, 409);
    assert.equal((await write).url, url);
    assert.deepEqual(new Uint8Array(await (await write).arrayBuffer()), bytes);
});

test("write capacity errors propagate before HTTP decoding and have a translation", async (t) => {
    const { fetch, calls } = await documentBridge(t);
    const result = fetch(origin + "/api/transactions", { method: "POST" });
    await new Promise(setImmediate);
    const message = "Write limit reached. Sign in again.";
    calls[0].reply({ error: message });
    await assert.rejects(result, { message });
    const labels = JSON.parse(
        readFileSync(new URL("../../common/ru.json", import.meta.url), "utf8"),
    );
    assert.ok(labels[message]);
});

test("only sanitized native errors reach the UI; writes are not replayed", async (t) => {
    const { native, fetch, calls } = await documentBridge(t);
    const result = fetch(origin + "/api/transactions/3", { method: "DELETE" });
    await new Promise(setImmediate);
    calls[0].reply({ error: "Offline." });
    await assert.rejects(result, { message: "Offline." });
    const server = native("server");
    calls[1].reject(new Error("unsanitized transport details"));
    await assert.rejects(server, (e) => !e.message.includes("unsanitized"));
    const missingStatus = fetch(origin + "/api/snapshot");
    calls[2].reply({});
    await assert.rejects(missingStatus, /Invalid/);
    assert.equal(calls.length, 3);
});

test("demo is immediate and irreversible even if the native acknowledgement fails", async (t) => {
    const { isolateDemo, native, fetch, memory, calls } = await documentBridge(t);
    memory.setItem("monori_token", "handle");
    memory.setItem("private", "data");
    const pending = fetch(origin + "/api/snapshot");
    const preparing = fetch(origin + "/api/transactions", { method: "POST", body: "{}" });
    isolateDemo();
    isolateDemo();
    assert.equal(memory.getItem("private"), null);
    assert.equal(memory.getItem("monori_token"), null);
    calls[0].reply({ status: 200, body: "AA==" });
    calls[1].reject(new Error("lost acknowledgement"));
    await assert.rejects(pending);
    await assert.rejects(preparing);
    await assert.rejects(fetch(origin + "/api/snapshot"), /offline/);
    for (const action of ["logout", "login", "connect", "unlock", "server", "request"]) {
        await assert.rejects(native(action), /offline/);
    }
    assert.deepEqual(
        calls.map((c) => c.input.action),
        ["request", "demo"],
    );
});

test("token removal clears memory and logs out once, invalidating pending responses", async (t) => {
    const { fetch, memory, calls, redirects } = await documentBridge(t);
    memory.setItem("monori_token", "handle");
    memory.setItem("private", "data");
    const pending = fetch(origin + "/api/snapshot");
    memory.removeItem("monori_token");
    memory.removeItem("monori_token");
    assert.equal(memory.getItem("private"), null);
    assert.deepEqual(calls[1].input, { action: "logout" });
    calls[0].reply({ status: 200 });
    calls[1].reply({ error: "Offline." });
    await assert.rejects(pending, /session/i);
    await new Promise(setImmediate);
    assert.deepEqual(redirects, ["/"]);
    assert.equal(calls.length, 2);
});

test("a successful API reply must include its payload", async (t) => {
    const { fetch, calls } = await documentBridge(t);
    const pending = fetch(origin + "/api/transactions", { method: "POST" });
    await new Promise((resolve) => setImmediate(resolve));
    calls[0].reply({ status: 200, headers: {} });
    await assert.rejects(pending, /Invalid iOS response/);
});

test("only an authenticated 401 for the current handle expires the session", async (t) => {
    const { fetch, memory, calls } = await documentBridge(t);
    const read = (handle) =>
        fetch(origin + "/api/changes", { headers: { Authorization: `Bearer ${handle}` } });
    memory.setItem("monori_token", "first");
    const stale = read("first");
    memory.setItem("monori_token", "second");
    calls[0].reply({ status: 401 });
    await assert.rejects(stale, /session/i);
    assert.equal(memory.getItem("monori_token"), "second");
    const current = read("second");
    memory.setItem("monori_token", "second");
    calls[1].reply({ status: 401 });
    assert.equal((await current).status, 401);
    assert.equal(memory.getItem("monori_token"), null);
    assert.deepEqual(calls[2].input, { action: "logout" });
    calls[2].reply({});
});
