import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createHash } from "node:crypto";
import ts from "typescript";
import focused from "../../../server/fixtures/focused.json" with { type: "json" };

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
function property(expression: ts.Expression) {
    if (ts.isPropertyAccessExpression(expression)) return expression.name.text;
    if (
        ts.isElementAccessExpression(expression) &&
        ts.isStringLiteralLike(expression.argumentExpression)
    )
        return expression.argumentExpression.text;
    if (ts.isIdentifier(expression)) return expression.text;
}
function mutates(node: ts.CallExpression) {
    const expr = node.expression;
    const method = property(expr) ?? "";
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
        ["Map", "Set"].includes(property(expr.expression.expression) ?? "")
    )
        return false;
    if (
        method === "fetch" &&
        node.arguments.length === 1 &&
        node.arguments[0] &&
        ts.isStringLiteralLike(node.arguments[0])
    )
        return false;
    return true;
}
export function inventory(file: string, source: string) {
    const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true);
    if (
        !("parseDiagnostics" in tree) ||
        !Array.isArray(tree.parseDiagnostics) ||
        tree.parseDiagnostics.length
    )
        throw new Error(`${file}: cannot verify browser setup in invalid source`);
    const entries: { line: number; method: string; hash: string }[] = [];
    const printer = ts.createPrinter({ removeComments: true });
    function walk(node: ts.Node, scope: string) {
        if (ts.isMethodDeclaration(node) || ts.isFunctionDeclaration(node))
            scope = node.name?.getText() ?? scope;
        if (ts.isBindingElement(node) && setters.has((node.propertyName ?? node.name).getText())) {
            throw new Error(`${file}: do not destructure setup helpers`);
        }
        if (
            (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) &&
            setters.has(property(node) ?? "") &&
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
            node.importClause?.phaseModifier !== ts.SyntaxKind.TypeKeyword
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
type Policy = { kind: string; reason: string; calls: string[] };

export function compare(file: string, source: string, policy?: Policy) {
    const allowed = [...(policy?.calls ?? [])];
    const errors = [];
    if (policy && (!policy.reason.trim() || !["action", "harness"].includes(policy.kind)))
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
export function checkScenarios(file: string, source: string) {
    const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true);
    const errors: string[] = [];
    const imports = new Set<string>();
    let tests = 0;
    for (const statement of tree.statements) {
        if (
            !ts.isImportDeclaration(statement) ||
            !ts.isStringLiteral(statement.moduleSpecifier) ||
            statement.moduleSpecifier.text !== "./fixtures/household.js"
        )
            continue;
        const bindings = statement.importClause?.namedBindings;
        if (bindings && ts.isNamedImports(bindings))
            for (const item of bindings.elements)
                if (!item.propertyName) imports.add(item.name.text);
    }
    function walk(node: ts.Node) {
        if (ts.isCallExpression(node)) {
            const callee = node.expression;
            const name = callee.getText();
            if (name === "scenario" || name === "claim") {
                const key = node.arguments[name === "claim" ? 1 : 0];
                if (
                    !imports.has(name) ||
                    !key ||
                    !ts.isStringLiteral(key) ||
                    !Object.hasOwn(focused, key.text)
                )
                    errors.push(
                        `${file}: use a literal ${name} key from server/fixtures/focused.json: ${node.getText()}`,
                    );
            }
            const selected =
                ts.isCallExpression(callee) && callee.expression.getText() === "scenario";
            if (name === "test" || selected) {
                tests++;
                const required = selected ? "prepared" : "household";
                const callback = node.arguments.at(-1);
                const binding =
                    callback && (ts.isArrowFunction(callback) || ts.isFunctionExpression(callback))
                        ? callback.parameters[0]?.name
                        : undefined;
                if (
                    (!selected && !imports.has("test")) ||
                    !binding ||
                    !ts.isObjectBindingPattern(binding) ||
                    !binding.elements.some((e) => (e.propertyName ?? e.name).getText() === required)
                )
                    errors.push(
                        `${file}: ${node.arguments[0]?.getText()} must request ${required} from fixtures/household.js`,
                    );
            }
        }
        ts.forEachChild(node, walk);
    }
    walk(tree);
    if (!tests) errors.push(`${file}: declare a household test or focused scenario`);
    return errors;
}

function sources() {
    const root = fileURLToPath(new URL("../", import.meta.url));
    return new Map(
        readdirSync(root, { recursive: true, encoding: "utf8" })
            .filter(
                (file) =>
                    /\.[cm]?[jt]sx?$/.test(file) &&
                    !["contract/setup.ts", "contract/setup.test.ts"].includes(file),
            )
            .sort()
            .map((file) => [file, readFileSync(join(root, file), "utf8")]),
    );
}
if (process.argv[1] !== undefined && pathToFileURL(process.argv[1]).href === import.meta.url) {
    const { default: policy } = await import("./writes.json", { with: { type: "json" } });
    const policies: Record<string, Policy> = policy;
    const files = sources();
    const errors = [...files].flatMap(([file, text]) => compare(file, text, policies[file]));
    for (const [file, text] of files)
        if (file.endsWith(".household.ts")) errors.push(...checkScenarios(file, text));
    for (const file of Object.keys(policy))
        if (!files.has(file)) errors.push(`${file}: remove stale file policy`);
    if (errors.length) {
        console.error(errors.join("\n"));
        process.exitCode = 1;
    } else console.log(`Checked ${files.size} browser sources; no legacy setup exemptions`);
}
