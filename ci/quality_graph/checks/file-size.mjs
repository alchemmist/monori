import { execFileSync } from "node:child_process";

const limit = 499;

function source(path) {
    return (
        (/\.(pyi?|rs|[cm]?[jt]sx?|css|html|sh|sql|jq|graphql)$/.test(path) ||
            path === "scripts/pre-commit") &&
        !/^(docs|web\/prototypes)\//.test(path) &&
        !/(^|\/)(tests?|__tests__|__mocks__|e2e|pgtests)\//.test(path) &&
        !/(^|\/)(test_.*\.py|conftest\.py|tests?\.rs)$|[._](test|spec)\.[^.]+$/.test(path) &&
        !/(^|\/)(generated|__snapshots__)\/|\.generated\./.test(path)
    );
}

// Read the committed tree, not the checkout: the same check works on shallow clones,
// after renames, and when local edits or generated build artifacts are present.
const maxBuffer = 64 * 1024 * 1024;
const tree = execFileSync("git", ["ls-tree", "-rz", "--full-tree", "HEAD"], {
    encoding: "utf8",
    maxBuffer,
});
const files = [];
for (const entry of tree.split("\0")) {
    if (!entry.startsWith("100")) continue;
    const tab = entry.indexOf("\t");
    const path = entry.slice(tab + 1);
    if (source(path)) files.push({ path, hash: entry.slice(0, tab).split(" ")[2] });
}

const data = execFileSync("git", ["cat-file", "--batch"], {
    input: files.map(({ hash }) => `${hash}\n`).join(""),
    maxBuffer,
});
let offset = 0;
let largest = 0;
for (const { path, hash } of files) {
    const start = data.indexOf(10, offset) + 1;
    const [oid, type, bytes] = data.toString("ascii", offset, start - 1).split(" ");
    if (oid !== hash || type !== "blob") throw new Error(`Missing Git blob for ${path}`);
    const end = start + Number(bytes);
    const text = data.toString("utf8", start, end);
    offset = end + 1;
    const lines = text.length === 0 ? 0 : text.split("\n").length - Number(text.endsWith("\n"));
    largest = Math.max(largest, lines);
    if (lines <= limit) continue;
    console.error(
        `${JSON.stringify(path)}: ${lines} lines; maximum ${limit}. Split by responsibility.`,
    );
    process.exitCode = 1;
}
console.log(`Checked ${files.length} source files. Largest: ${largest} lines.`);
