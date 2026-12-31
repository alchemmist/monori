import { strict as assert } from "node:assert";
import { test } from "node:test";
const sent = [];
const origin = "https://tauri.localhost";
globalThis.window = globalThis;
globalThis.location = { origin };
globalThis.MonoriNative = { postMessage: (message) => sent.push(JSON.parse(message)) };
await import("./bridge.js");
function respond(id, fields) {
    MonoriNative.onmessage({ data: JSON.stringify({ id, ...fields }) });
}
test("no external fetch or pre-aborted financial request reaches Android", async () => {
    await assert.rejects(fetch("https://example.org/api/auth/me"), /blocked/);
    await assert.rejects(
        fetch(origin + "/api/transactions", { method: "POST", signal: AbortSignal.abort() }),
        { name: "AbortError" },
    );
    assert.equal(sent.length, 0);
});
test("parallel replies preserve binary bytes, request path, 304 and ETag", async () => {
    const first = fetch(origin + "/api/snapshot?offset=2", {
        headers: { authorization: "Bearer handle" },
    });
    const second = fetch(origin + "/api/changes");
    const [a, b] = sent.splice(0);
    assert.equal(a.headers.authorization, "Bearer handle");
    assert.equal(a.path, "/api/snapshot?offset=2");
    respond(b.id, { status: 304, headers: { ETag: "v1" } });
    respond(a.id, { status: 200, body: "AAD/" });
    assert.deepEqual(
        new Uint8Array(await (await first).arrayBuffer()),
        new Uint8Array([0, 0, 255]),
    );
    assert.equal((await second).status, 304);
    assert.equal((await second).headers.get("etag"), "v1");
});
test("lost response is surfaced without replay", async () => {
    const result = fetch(origin + "/api/transactions/3", { method: "DELETE" });
    respond(sent[0].id, { error: "offline" });
    await assert.rejects(result, /offline/);
    assert.equal(sent.splice(0).length, 1);
});
test("demo cannot reach the server or change native sign-in", async () => {
    const { isolateDemo, native } = await import("./bridge.js");
    isolateDemo();
    await assert.rejects(fetch(origin + "/api/snapshot"), /offline/);
    await assert.rejects(fetch(origin + "/api/transactions", { method: "POST" }), /offline/);
    await assert.rejects(native("logout"), /offline/);
    for (const op of ["check", "daily", "download", "install", "auto"]) {
        await assert.rejects(native("update", { op }), /offline/);
    }
    assert.equal(sent.length, 0);
});
