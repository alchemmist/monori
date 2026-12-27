import { execFileSync } from "node:child_process";

function git(...args) {
    return execFileSync("git", args, { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
}

export function testSource(path) {
    return (
        /\.rs$/.test(path) ||
        (/\.(py|[cm]?[jt]sx?)$/.test(path) &&
            /(^|\/)(tests?|__tests__|e2e|pgtests)\/|(^|\/)test_|[._](test|spec)\./.test(path))
    );
}

// Compare multisets across the whole patch so moving tests preserves the baseline.
export function check(include, extract, direction, message) {
    const base = process.argv[2];
    if (!base) throw new Error("Expected base revision");
    const fields = git(
        "diff",
        "--raw",
        "--no-abbrev",
        "--no-renames",
        "-z",
        `${base}...HEAD`,
        "--",
    ).split("\0");
    const changes = new Map();
    for (let i = 0; i < fields.length - 1; i += 2) {
        const [oldMode, mode, before, after] = fields[i].split(" ");
        const path = fields[i + 1];
        if (!include(path)) continue;
        for (const [regular, blob, sign] of [
            [oldMode.startsWith(":100"), before, -1],
            [mode.startsWith("100"), after, 1],
        ]) {
            if (!regular) continue;
            const lines = git("cat-file", "blob", blob).split("\n");
            lines.forEach((line, index) => {
                for (const key of extract(line.trim(), path)) {
                    const entry = changes.get(key) ?? { delta: 0 };
                    entry.delta += sign;
                    if (sign === direction) entry.location = `${JSON.stringify(path)}:${index + 1}`;
                    changes.set(key, entry);
                }
            });
        }
    }
    for (const [key, { delta, location }] of changes) {
        if (delta * direction <= 0) continue;
        console.error(
            `${location}: ${message}: ${key} (${Math.abs(delta)} net; sample ${direction < 0 ? "base" : "head"} location)`,
        );
        process.exitCode = 1;
    }
}
