import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const checker = fileURLToPath(new URL("../quality_graph/checks/file-size.mjs", import.meta.url));

test("check all committed production sources independently of their history", (t) => {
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
    const check = () => spawnSync(process.execPath, [checker], { cwd, encoding: "utf8" });
    git("init", "-q");
    write("old.py", 499);
    writeFileSync(join(cwd, "unicode.js"), "🌙\n".repeat(499));
    write("screen.tsx", 499);
    for (const dir of [
        "server/tests",
        "scripts/pgtests",
        "mfk/tests",
        "web/e2e",
        "web/src/test",
        "docs",
        "web/prototypes",
    ]) {
        mkdirSync(join(cwd, dir), { recursive: true });
        write(`${dir}/example.ts`, 900);
    }
    for (const file of ["test_app.py", "app.test.tsx", "app.spec.ts", "app_test.py"]) {
        write(file, 900);
    }
    mkdirSync(join(cwd, "server/migrations"), { recursive: true });
    write("server/migrations/legacy.py", 499);
    write("client.generated.ts", 800);
    commit();
    const passing = check();
    assert.equal(passing.status, 0, passing.stderr);
    git("mv", "old.py", "new name.py");
    write("new name.py", 600);
    write("screen.tsx", 500);
    write("kernel.rs", 501);
    commit();
    write("other.js", 1);
    commit();
    write("screen.tsx", 1);
    const failing = check();
    assert.equal(failing.status, 1);
    assert.match(failing.stderr, /new name.py.*maximum 499/);
    assert.match(failing.stderr, /screen.tsx.*maximum 499/);
    assert.match(failing.stderr, /kernel.rs.*maximum 499/);
});
