import { execFileSync } from "node:child_process";

const limit = 499;
const base = process.argv[2];
if (!base) throw new Error("Expected a base revision, e.g. origin/main");

function git(...args) {
    return execFileSync("git", args, { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
}

function source(path) {
    return (
        /\.(pyi?|rs|[cm]?[jt]sx?|css|html|sh|sql)$/.test(path) &&
        !/^(docs|web\/prototypes)\//.test(path) &&
        !/(^|\/)(tests?|__tests__|e2e|fixtures|pgtests)\//.test(path) &&
        !/(^|\/)(test_|conftest\.py$)|[._](test|spec)\.[^.]+$/.test(path) &&
        !/^server\/(migrations|postgres)\//.test(path) &&
        !/(^|\/)(generated|__snapshots__)\/|\.generated\./.test(path)
    );
}

function lines(blob) {
    const text = git("cat-file", "blob", blob);
    return text.split("\n").length - Number(text.endsWith("\n"));
}

const diff = git(
    "diff",
    "--raw",
    "--no-abbrev",
    "-z",
    "-M",
    "--diff-filter=AMRT",
    `${base}...HEAD`,
    "--",
);
const fields = diff.split("\0");
for (let i = 0; i < fields.length - 1;) {
    const [oldMode, mode, before, after, status] = fields[i++].split(" ");
    const previousPath = fields[i++];
    const path = status.startsWith("R") ? fields[i++] : previousPath;
    if (!mode.startsWith("100") || !source(path)) continue;
    const current = lines(after);
    if (current <= limit) continue;
    const previous = oldMode.startsWith(":100") && source(previousPath) ? lines(before) : 0;
    if (current <= previous) continue;
    console.error(
        `${JSON.stringify(path)}: ${current} lines; maximum ${Math.max(limit, previous)} (base: ${previous}). Split by responsibility.`,
    );
    process.exitCode = 1;
}
