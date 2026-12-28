import { check, testSource } from "./integrity-diff.mjs";
check(
    testSource,
    (line, path) => {
        const pattern = path.endsWith(".py")
            ? /^(?:async )?def test\w*\s*\(/
            : path.endsWith(".rs")
              ? /^#\[(?:\w+::)?test[\](]/
              : /^(?:await\s+)?(?:(?:it|test)(?:\.(?:each|concurrent|skip|only|fails|todo|serial|for))*|scenario\(["'][\w-]+["']\))\s*\(/;
        return pattern.test(line) ? ["test declarations"] : [];
    },
    -1,
    "Restore lost test cases",
);
