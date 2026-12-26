// Copyright (c) 2026
// Inspect static declarations, never execute a PR's components or stylesheets.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const web = createRequire(new URL("../../../web/package.json", import.meta.url));
const postcss = web("postcss");
const ts = web("typescript");

function cssBlocks(source) {
    const scopes = new Map();
    postcss.parse(source).walkRules((rule) => {
        if (!scopes.has(rule.parent)) scopes.set(rule.parent, new Map());
        const blocks = scopes.get(rule.parent);
        for (const selector of rule.selectors) {
            if (!blocks.has(selector)) blocks.set(selector, new Map());
            const props = blocks.get(selector);
            for (const node of rule.nodes) {
                if (node.type !== "decl") continue;
                props.set(node.prop.toLowerCase(), {
                    value: node.value,
                    start: node.source.start.line,
                    end: node.source.end.line,
                });
            }
        }
    });
    const result = [];
    for (const blocks of scopes.values()) {
        for (const [selector, own] of blocks) {
            // Peel same-element modifiers, never a descendant or a BEM __element.
            let base = selector;
            const props = new Map(own);
            while (true) {
                const next = base.replace(
                    /(?<=[a-zA-Z0-9-])(?:_[a-z][a-z0-9-]*|\.[\w-]+|:[\w-]+)$/,
                    "",
                );
                if (next === base) break;
                base = next;
                for (const [name, decl] of blocks.get(base) ?? []) {
                    if (!props.has(name)) props.set(name, decl);
                }
            }
            result.push({ props });
        }
    }
    return result;
}

function styleBlocks(path, source) {
    const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest);
    const line = (pos) => file.getLineAndCharacterOfPosition(pos).line + 1;
    const blocks = [];
    function visit(node) {
        if (ts.isObjectLiteralExpression(node)) {
            const props = new Map();
            for (const prop of node.properties) {
                if (!ts.isPropertyAssignment(prop)) continue;
                const val = prop.initializer;
                if (!ts.isStringLiteralLike(val) && !ts.isNumericLiteral(val)) continue;
                const name = prop.name.text?.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);
                if (!name) continue;
                props.set(name, {
                    value: ts.isNumericLiteral(val) ? `${val.text}px` : val.text,
                    start: line(prop.getStart(file)),
                    end: line(prop.end),
                });
            }
            if (props.size) blocks.push({ props });
        }
        ts.forEachChild(node, visit);
    }
    visit(file);
    return blocks;
}

const zero = /^0+(?:\.0+)?(?:px|rem|em|%)?$/i;
function rounded(value) {
    const corners = postcss.list.space(value.split("/")[0]);
    const left = [corners[0], corners[3] ?? corners[1] ?? corners[0]];
    return left.some((v) => v && !zero.test(v) && !/^(none|initial|unset|inherit)$/.test(v));
}

function thick(value) {
    const length = /^(\d*\.?\d+)(px|rem|em)$/i.exec(value);
    return length ? Number(length[1]) * (length[2] === "px" ? 1 : 16) >= 2 : value === "thick";
}

function accent(name, value) {
    return postcss.list.comma(value.toLowerCase()).some((layer) => {
        const tokens = postcss.list.space(layer);
        if (tokens.some((t) => ["transparent", "none", "hidden"].includes(t))) return false;
        if (name !== "box-shadow") return tokens.some(thick);
        if (!tokens.includes("inset")) return false;
        const [x, y, ...rest] = tokens.filter((t) => /^[+\-.\d]/.test(t));
        return thick(x) && zero.test(y) && rest.every((t) => zero.test(t));
    });
}

export function scan(path, source, added) {
    const blocks = path.endsWith(".css") ? cssBlocks(source) : styleBlocks(path, source);
    const findings = new Set();
    for (const { props } of blocks) {
        const radii = ["border-radius", "border-top-left-radius", "border-bottom-left-radius"]
            .map((name) => props.get(name))
            .filter((d) => d && rounded(d.value));
        if (!radii.length) continue;
        for (const name of [
            "box-shadow",
            "border-left",
            "border-inline-start",
            "border-left-width",
            "border-inline-start-width",
        ]) {
            const stripe = props.get(name);
            if (!stripe || !accent(name, stripe.value)) continue;
            const evidence = [stripe, ...radii];
            if (name !== "box-shadow") {
                const side = name.replace(/-width$/, "");
                const style = props.get(`${side}-style`);
                const color = props.get(`${side}-color`);
                if (color?.value === "transparent" || ["none", "hidden"].includes(style?.value))
                    continue;
                if (
                    name.endsWith("-width") &&
                    !style &&
                    !props.has("border-style") &&
                    !props.has("border")
                )
                    continue;
                if (style) evidence.push(style);
                if (color) evidence.push(color);
                const paired = name.replace(
                    /left|inline-start/,
                    side === "border-left" ? "right" : "inline-end",
                );
                if (props.get(paired)?.value === stripe.value) continue;
            }
            const changed = evidence.find((d) => {
                for (let i = d.start; i <= d.end; i++) if (added.has(i)) return true;
                return false;
            });
            if (changed)
                findings.add(
                    `${path}:${changed.start}: rounded left accent (${name}). Use background and foreground color instead.`,
                );
        }
    }
    return [...findings];
}

function git(...args) {
    return execFileSync("git", args, { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const base = git("merge-base", process.argv[2], "HEAD").trim();
    const paths = git(
        "diff",
        "--name-only",
        "-z",
        "--diff-filter=AMR",
        base,
        "--",
        "web/src",
    ).split("\0");
    for (const path of paths.filter((p) => /\.(css|[jt]sx?)$/.test(p))) {
        const diff = git("diff", "--no-color", "--unified=0", base, "--", path);
        const added = new Set();
        for (const [, start, count = "1"] of diff.matchAll(/^@@ -[\d,]+ \+(\d+)(?:,(\d+))? @@/gm)) {
            for (let i = 0; i < Number(count); i++) added.add(Number(start) + i);
        }
        for (const message of scan(path, readFileSync(path, "utf8"), added)) {
            console.error(message);
            process.exitCode = 1;
        }
    }
}
