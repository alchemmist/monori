import { check, testSource } from "./integrity-diff.mjs";
check(
    testSource,
    (line, path) => {
        const pattern = path.endsWith(".py")
            ? /^(?:assert\b|self\.assert\w+\(|with pytest\.raises\()/
            : path.endsWith(".rs")
              ? /^assert(?:_eq|_ne)?!\(/
              : /^(?:await )?(?:expect(?:\.soft)?\(|assert[.(])/;
        return pattern.test(line) ? ["assertion statements"] : [];
    },
    -1,
    "Restore lost assertions",
);
