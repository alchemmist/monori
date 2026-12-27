import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const checker = fileURLToPath(new URL("../quality_graph/checks/pr-size.mjs", import.meta.url));

test("PR size counts all additions and deletions since the merge base", (t) => {
    const cwd = mkdtempSync(join(tmpdir(), "pr-size-"));
    t.after(() => rmSync(cwd, { recursive: true, force: true }));
    const git = (...args) => execFileSync("git", args, { cwd });
    const commit = () => {
        git("add", ".");
        git("commit", "--no-gpg-sign", "-qm", "fixture");
    };
    const write = (path, count) => writeFileSync(join(cwd, path), `${path}\n`.repeat(count));
    const report = join(cwd, ".git", "pr-size.json");
    const result = () => JSON.parse(readFileSync(report, "utf8"));
    const check = () =>
        spawnSync(process.execPath, [checker, "main", "feature", report], {
            cwd,
            encoding: "utf8",
        });
    git("init", "-q", "-b", "main");
    git("config", "user.name", "test");
    git("config", "user.email", "test@example.com");
    write("old.py", 700);
    write("rename.ts", 100);
    commit();
    git("branch", "feature");
    write("unrelated.rs", 2000);
    commit();
    git("checkout", "-q", "feature");
    git("rm", "old.py");
    git("mv", "rename.ts", "new name.ts");
    write("docs.md", 300);
    write("widget.test.ts", 400);
    write("client.generated.ts", 100);
    writeFileSync(join(cwd, "asset.bin"), Buffer.from([0, 1, 2]));
    commit();
    const passing = check();
    assert.equal(passing.status, 0, passing.stderr);
    assert.equal(result().status, "passed");
    assert.match(passing.stdout, /\+800 -700 = 1500/);
    write("client.generated.ts", 101);
    commit();
    git("checkout", "-q", "main");
    const failing = check();
    assert.equal(failing.status, 1);
    assert.equal(result().status, "failed");
    assert.equal(result().failureKind, "quality");
    assert.match(failing.stdout, /\+801 -700 = 1501/);
    assert.match(failing.stderr, /Split this PR/);
});
