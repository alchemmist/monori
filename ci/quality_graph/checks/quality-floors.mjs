import { check } from "./integrity-diff.mjs";
check(
    (path) => ["Makefile", "qg.yaml", "web/vite.config.ts"].includes(path),
    (line, path) => {
        const pattern =
            path === "web/vite.config.ts"
                ? /(lines|statements):\s*(\d+)/g
                : /(MUTATION(?:_DIFF)?_THRESHOLD\s*\?=\s*|--fail-under=)(\d+)/g;
        return Array.from(line.matchAll(pattern)).flatMap(([, name, value]) => {
            const floor = Number(value);
            if (floor > 100) throw new Error("Invalid percentage");
            return Array.from(
                { length: floor },
                (_, i) => `${path} ${name.trim()} minimum ${i + 1}%`,
            );
        });
    },
    -1,
    "Coverage or mutation requirement reduced",
);
