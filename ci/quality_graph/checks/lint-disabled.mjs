import { check } from "./integrity-diff.mjs";
check(
    (path) =>
        /(^|\/)(eslint\.config\.[cm]?js|\.oxlintrc\.json|\.stylelintrc\.json|stylelint\.config\.[cm]?js)$/.test(
            path,
        ),
    (line, path) => {
        const match = line.match(/^["']?([\w@/.-]+)["']?\s*:\s*\[?\s*(?:["']off["']|0\b|null\b)/);
        return match ? [`${path}: ${match[1]}`] : [];
    },
    1,
    "Restore disabled lint rule",
);
