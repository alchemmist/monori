import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createHash } from "node:crypto";
import ts from "typescript";

// A frozen migration inventory, not an exemption by filename. Fingerprint each
// operation and its nearest named test/helper, excluding comments and formatting.
const setters = new Set([
    "addTransaction",
    "createAccount",
    "createGroup",
    "createCategory",
    "setBudget",
    "replaceSplits",
    "reorderGroups",
    "seedSecondPage",
]);
const verbs = new Set(["post", "put", "patch", "delete", "fetch", "sendBeacon"]);
function property(expression) {
    if (ts.isPropertyAccessExpression(expression)) return expression.name.text;
    if (
        ts.isElementAccessExpression(expression) &&
        ts.isStringLiteralLike(expression.argumentExpression)
    )
        return expression.argumentExpression.text;
    if (ts.isIdentifier(expression)) return expression.text;
}
function mutates(node) {
    const expr = node.expression;
    const method = property(expr);
    if (setters.has(method)) return true;
    if (
        ts.isElementAccessExpression(expr) &&
        !method &&
        /(api|request)$/i.test(expr.expression.getText())
    )
        return true;
    if (!verbs.has(method)) return false;
    if (
        method === "delete" &&
        ts.isPropertyAccessExpression(expr) &&
        ts.isNewExpression(expr.expression) &&
        ["Map", "Set"].includes(property(expr.expression.expression))
    )
        return false;
    if (
        method === "fetch" &&
        node.arguments.length === 1 &&
        ts.isStringLiteralLike(node.arguments[0])
    )
        return false;
    return true;
}
export function inventory(file, source) {
    const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true);
    if (tree.parseDiagnostics.length)
        throw new Error(`${file}: cannot verify browser setup in invalid source`);
    const entries = [];
    const printer = ts.createPrinter({ removeComments: true });
    function walk(node, scope) {
        if (ts.isMethodDeclaration(node) || ts.isFunctionDeclaration(node))
            scope = node.name?.getText() ?? scope;
        if (ts.isBindingElement(node) && setters.has((node.propertyName ?? node.name).getText())) {
            throw new Error(`${file}: do not destructure setup helpers`);
        }
        if (
            (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) &&
            setters.has(property(node)) &&
            !(ts.isCallExpression(node.parent) && node.parent.expression === node)
        ) {
            throw new Error(`${file}: do not alias setup helpers`);
        }
        if (
            ts.isImportDeclaration(node) &&
            ts.isStringLiteral(node.moduleSpecifier) &&
            /\/src\/(?:api|demo\/seedDemo|[a-zA-Z]+Api)(?:\.js)?$/.test(
                node.moduleSpecifier.text,
            ) &&
            !node.importClause?.isTypeOnly
        ) {
            throw new Error(`${file}: do not import application write clients`);
        }
        if (ts.isCallExpression(node)) {
            if (node.expression.getText() === "test") scope = node.arguments[0]?.getText() ?? scope;
            if (
                ts.isCallExpression(node.expression) &&
                node.expression.expression.getText() === "scenario"
            )
                scope = `${node.expression.getText()}:${node.arguments[0]?.getText()}`;
            if (mutates(node)) {
                const code = printer.printNode(ts.EmitHint.Expression, node, tree);
                const hash = createHash("sha256")
                    .update(`${file}\n${scope}\n${code}`)
                    .digest("hex")
                    .slice(0, 20);
                const line = tree.getLineAndCharacterOfPosition(node.getStart()).line + 1;
                entries.push({ line, method: property(node.expression) ?? "dynamic", hash });
            }
        }
        ts.forEachChild(node, (child) => walk(child, scope));
    }
    walk(tree, "module");
    return entries;
}
export function compare(file, source, policy) {
    const allowed = [...(policy?.calls ?? [])];
    const errors = [];
    if (
        policy &&
        (!policy.reason?.trim() || !["legacy", "action", "harness"].includes(policy.kind))
    )
        errors.push(`${file}: missing reviewed setup policy`);
    for (const entry of inventory(file, source)) {
        const index = allowed.indexOf(`${entry.method}:${entry.hash}`);
        if (index < 0)
            errors.push(
                `${file}:${entry.line}: new or changed ${entry.method} write. Use a household handle or document an action under test.`,
            );
        else allowed.splice(index, 1);
    }
    if (allowed.length) errors.push(`${file}: remove ${allowed.length} stale setup exceptions`);
    return errors;
}
export function sources() {
    const root = fileURLToPath(new URL("../", import.meta.url));
    return new Map(
        readdirSync(root, { recursive: true })
            .filter(
                (file) =>
                    /\.[cm]?[jt]sx?$/.test(file) &&
                    !["contract/setup.js", "contract/setup.test.js"].includes(file),
            )
            .sort()
            .map((file) => [file, readFileSync(join(root, file), "utf8")]),
    );
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
    const policy = JSON.parse(readFileSync(new URL("./writes.json", import.meta.url), "utf8"));
    const files = sources();
    const errors = [...files].flatMap(([file, text]) => compare(file, text, policy[file]));
    for (const file of Object.keys(policy))
        if (!files.has(file)) errors.push(`${file}: remove stale file policy`);
    if (errors.length) {
        console.error(errors.join("\n"));
        process.exitCode = 1;
    } else
        console.log(
            `Checked ${files.size} browser sources; ${Object.values(policy)
                .filter((p) => p.kind === "legacy")
                .reduce((n, p) => n + p.calls.length, 0)} legacy setup sites remain`,
        );
}
