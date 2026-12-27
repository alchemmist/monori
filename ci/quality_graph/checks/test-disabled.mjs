import { check, testSource } from "./integrity-diff.mjs";
check(
    testSource,
    (line, path) => {
        const pattern = path.endsWith(".py")
            ? /^(?:@?(?:pytest\.mark\.(?:skipif|skip|xfail)|pytest\.(?:skip|xfail)|(?:unittest\.)?skip(?:If|Unless)?|self\.skipTest)\b)/
            : path.endsWith(".rs")
              ? /^#\[ignore\b/
              : /^(?:x(?:it|test|describe)\(|(?:it|test|describe)(?:\.\w+)*\.(?:skip|only|todo|fixme|skipIf)\b)/;
        return pattern.test(line) ? [line] : [];
    },
    1,
    "Remove new skipped, focused or disabled tests",
);
