import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

test("Integrity gates reject regressions but allow moves and stronger floors", (t) => {
    const cwd = mkdtempSync(join(tmpdir(), "integrity-"));
    t.after(() => rmSync(cwd, { recursive: true, force: true }));
    const git = (...args) => execFileSync("git", args, { cwd });
    const write = (name, body) => writeFileSync(join(cwd, name), body);
    const commit = () => {
        git("add", ".");
        git("commit", "--no-gpg-sign", "-qm", "fixture");
    };
    git("init", "-q", "-b", "main");
    git("config", "user.name", "test");
    git("config", "user.email", "test@example.com");
    write("test_a.py", "def test_a():\n    assert value == 3\n");
    write("Makefile", "MUTATION_DIFF_THRESHOLD ?= 90\n");
    commit();
    git("checkout", "-qb", "feature");
    renameSync(join(cwd, "test_a.py"), join(cwd, "test_b.py"));
    write("Makefile", "MUTATION_DIFF_THRESHOLD ?= 91\n");
    commit();
    const gates = [
        "test-count",
        "assertion-count",
        "test-disabled",
        "assertion-stubs",
        "lint-disabled",
        "quality-floors",
    ];
    function run(name, status, base = "main") {
        const script = fileURLToPath(
            new URL(`../quality_graph/checks/${name}.mjs`, import.meta.url),
        );
        const result = spawnSync(process.execPath, [script, base], { cwd, encoding: "utf8" });
        assert.equal(result.status, status, `${name}: ${result.stderr}`);
        if (status) assert.match(result.stderr, /net; sample/);
    }
    for (const name of gates) run(name, 0);
    git("rm", "test_b.py");
    write("Makefile", "MUTATION_DIFF_THRESHOLD ?= 89\n");
    write("eslint.config.mjs", '"no-undef": "off",\n');
    write("a.spec.ts", 'describe.skip("suite", () => {});\n');
    commit();
    for (const name of gates) run(name, Number(name !== "assertion-stubs"));
    write("test_b.py", "@pytest.mark.skip\ndef test_b():\n    assert True\n");
    git("rm", "a.spec.ts");
    commit();
    run("assertion-stubs", 1);
    run("test-disabled", 1);
    run("assertion-count", 0);
    run("test-count", 0);
    write("a.spec.ts", 'test("first", fn);\ntest("second", fn);\n');
    commit();
    write("a.spec.ts", 'await test("first", fn);\nscenario("goal")(\n    "second", fn);\n');
    commit();
    run("test-count", 0, "HEAD^");
    write("a.spec.ts", 'await test("first", fn);\nscenario("goal");\n');
    commit();
    run("test-count", 1, "HEAD^");
});
