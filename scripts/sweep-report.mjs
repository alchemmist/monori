import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const read = (path) => JSON.parse(readFileSync(path, "utf8"));

export function frontend(files) {
    const findings = [];
    let killed = 0;
    for (const [file, { mutants }] of Object.entries(files)) {
        for (const { id, location, mutatorName, status } of mutants) {
            if (["Killed", "Timeout"].includes(status)) killed++;
            else if (["Survived", "NoCoverage"].includes(status)) {
                findings.push({
                    file,
                    id,
                    status,
                    line: location.start.line,
                    column: location.start.column,
                    operator: mutatorName,
                });
            } else if (!["Ignored", "CompileError", "RuntimeError"].includes(status))
                throw Error("Incomplete Stryker run");
        }
    }
    return summary(killed, killed + findings.length, findings);
}

export function backend(stats, metadata) {
    const findings = [];
    for (const [file, results] of metadata) {
        for (const [id, code] of Object.entries(results)) {
            if (code === null || code === 2) throw Error("Untested mutant");
            if ([0, 5, 33].includes(code))
                findings.push({ file, id, status: code === 0 ? "Survived" : "NoCoverage" });
        }
    }
    const { killed, survived, timeout, suspicious } = stats;
    if (
        stats.check_was_interrupted_by_user ||
        findings.filter((f) => f.status === "NoCoverage").length !== stats.no_tests ||
        findings.filter((f) => f.status === "Survived").length !== survived
    )
        throw Error("Incomplete mutmut run");
    return summary(killed, killed + survived + timeout + suspicious, findings);
}

function summary(killed, total, findings) {
    if (
        !Number.isSafeInteger(total) ||
        total < 1 ||
        !Number.isSafeInteger(killed) ||
        killed < 0 ||
        killed > total
    )
        throw Error("Invalid mutation totals");
    return { score: Number(((100 * killed) / total).toFixed(2)), killed, total, findings };
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
    const [, , scope, sha] = process.argv;
    if (!["front", "back"].includes(scope) || !/^[a-f0-9]{40}$/.test(sha))
        throw Error("Expected scope and commit");
    const result =
        scope === "front"
            ? frontend(read("web/reports/stryker-incremental.json").files)
            : backend(
                  read("mutants/mutmut-cicd-stats.json"),
                  readdirSync("mutants", { recursive: true })
                      .filter((file) => file.endsWith(".py.meta"))
                      .map((file) => [
                          file.slice(0, -5).replace(/^monori\//, ""),
                          read("mutants/" + file).exit_code_by_key,
                      ]),
              );
    writeFileSync(`${scope}.json`, JSON.stringify({ sha, scope, ...result }));
}
