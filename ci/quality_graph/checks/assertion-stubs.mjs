import { check, testSource } from "./integrity-diff.mjs";
check(
    testSource,
    (line, path) => {
        const pattern = path.endsWith(".py")
            ? /^assert\s*\(?True\)?\s*(?:$|[,#])/
            : path.endsWith(".rs")
              ? /^assert!\(true\s*[,)]/
              : /^expect\(true\)\.(?:toBe\(true\)|toBeTruthy\(\))/;
        return pattern.test(line) ? [line] : [];
    },
    1,
    "Replace constant assertions with real checks",
);
