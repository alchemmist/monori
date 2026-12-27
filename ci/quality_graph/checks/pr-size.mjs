import { execFileSync } from "node:child_process";

const limit = 1500;
const [base, head = "HEAD"] = process.argv.slice(2);
if (!base || !head) throw new Error("Expected a base and head revision");

// Without -z Git quotes tabs and newlines in filenames. Only the first two fields matter.
const stats = execFileSync(
    "git",
    ["diff", "--numstat", "--find-renames", "--no-ext-diff", `${base}...${head}`, "--"],
    { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 },
);
let additions = 0;
let deletions = 0;
for (const row of stats.split("\n")) {
    if (!row) continue;
    const [added, deleted] = row.split("\t", 2);
    if (added === "-" && deleted === "-") continue; // Binary files have no line counts.
    additions += Number(added);
    deletions += Number(deleted);
}
const total = additions + deletions;
if (!Number.isSafeInteger(total)) throw new Error("Invalid git diff --numstat output");
console.log(`PR size: +${additions} -${deletions} = ${total} changed lines (limit: ${limit}).`);
if (total > limit) {
    console.error("Split this PR into smaller, independently reviewable changes.");
    process.exitCode = 1;
}
