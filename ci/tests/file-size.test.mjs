import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const checker = fileURLToPath(new URL("../quality_graph/checks/file-size.mjs", import.meta.url));

test("ratchet compares Git blobs with the base, including renames", (t) => {
    const cwd = mkdtempSync(join(tmpdir(), "file-size-"));
    t.after(() => rmSync(cwd, { recursive: true, force: true }));
    const git = (...args) => execFileSync("git", args, { cwd });
    const write = (path, count, label = path) =>
        writeFileSync(
            join(cwd, path),
            Array.from({ length: count }, (_, i) => `${label} ${i}`).join("\r\n"),
        );
    const commit = () => {
        git("add", ".");
        git(
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "test",
        );
    };
    const check = () => spawnSync(process.execPath, [checker, "HEAD^"], { cwd, encoding: "utf8" });
    git("init", "-q");
    write("old.py", 700);
    commit();
    git("mv", "old.py", "new name.py");
    write("new name.py", 600, "old.py");
    write("test.tsx", 500);
    mkdirSync(join(cwd, "server/migrations"), { recursive: true });
    write("server/migrations/legacy.py", 800);
    write("client.generated.ts", 800);
    commit();
    const passing = check();
    assert.equal(passing.status, 0, passing.stderr);
    write("new name.py", 601, "old.py");
    write("test.tsx", 501);
    write("kernel.rs", 501);
    commit();
    const failing = check();
    assert.equal(failing.status, 1);
    assert.match(failing.stderr, /new name.py.*maximum 600/);
    assert.match(failing.stderr, /test.tsx.*maximum 500/);
    assert.match(failing.stderr, /kernel.rs.*maximum 500/);
});
