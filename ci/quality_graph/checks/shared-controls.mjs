// Inspect source, not a diff: old violations must not become a permanent baseline.
import { readFileSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const ts = createRequire(new URL("../../../web/package.json", import.meta.url))("typescript");
const rules = {
    select: {
        owner: "web/src/ui/InlineSelect.tsx",
        replacement: "InlineSelect (or its FSelect form wrapper)",
        custom: /(?:Select|Dropdown|ComboBox|Combobox|Listbox)$/,
        delegates: new Set(["InlineSelect", "FSelect"]),
        primitive:
            /^(select|option|optgroup|datalist|Select|MultiSelect|NativeSelect|Autocomplete|Combobox|useCombobox|Listbox|ListBox|TagsInput)$/,
        packages:
            /^(react-select|@radix-ui\/react-select|@mui\/material\/(Select|Autocomplete))(\/|$)/,
    },
    calendar: {
        owner: "web/src/components/TransactionCalendar.tsx",
        replacement: 'TransactionCalendar with type="default" or type="range"',
        custom: /(?:Calendar|DatePicker|RangePicker|PeriodPicker)$/,
        delegates: new Set([
            "TransactionCalendar",
            "TransactionDateFilter",
            "DateField",
            "TransactionDateCell",
        ]),
        primitive:
            /^(Calendar|CalendarMonth|DateInput|DateTimePicker|DateRangePicker|DatePicker|MonthPicker|YearPicker|DateRangeInput)(Input)?$/,
        packages:
            /^(@mantine\/dates|react-calendar|react-datepicker|react-day-picker|@mui\/x-date-pickers)(\/|$)/,
    },
};

function literal(node) {
    if (node && ts.isJsxExpression(node)) node = node.expression;
    return node && ts.isStringLiteralLike(node) ? node.text : undefined;
}

export function scan(kind, path, source) {
    const rule = rules[kind];
    const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true);
    const errors = [];
    const icons = new Set();
    const owner = path === rule.owner;
    function primitive(name) {
        if (
            owner &&
            (kind === "select" ? ["Combobox", "useCombobox"].includes(name) : name === "DatePicker")
        )
            return false;
        return rule.primitive.test(name);
    }
    function delegates(node) {
        if (
            (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) &&
            rule.delegates.has(node.tagName.getText(file))
        )
            return true;
        return ts.forEachChild(node, delegates);
    }
    function report(node, reason) {
        const { line, character } = file.getLineAndCharacterOfPosition(node.getStart(file));
        errors.push(`${path}:${line + 1}:${character + 1}: ${reason}: use ${rule.replacement}`);
    }
    function attribute(node, key, value) {
        if (!value) return;
        if (
            kind === "select" &&
            ((key === "role" && /^(combobox|listbox|option)$/.test(value)) ||
                (key === "aria-haspopup" && value === "listbox") ||
                (key === "component" && value === "select"))
        )
            report(node, `${key}=${value}`);
        if (
            kind === "calendar" &&
            key === "type" &&
            /^(date|datetime-local|month|week)$/i.test(value)
        )
            report(node, `type=${value}`);
    }
    function visit(node) {
        if (
            !owner &&
            (ts.isFunctionDeclaration(node) ||
                ts.isVariableDeclaration(node) ||
                ts.isClassDeclaration(node)) &&
            node.name &&
            ts.isIdentifier(node.name)
        ) {
            const name = node.name.text;
            const body = ts.isVariableDeclaration(node) ? node.initializer : node;
            if (
                /^[A-Z]/.test(name) &&
                rule.custom.test(name) &&
                body &&
                (ts.isClassDeclaration(body) ||
                    ts.isFunctionDeclaration(body) ||
                    ts.isFunctionExpression(body) ||
                    ts.isArrowFunction(body)) &&
                !delegates(body)
            )
                report(node.name, name);
        }
        if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
            const pkg = literal(node.moduleSpecifier);
            const clause = ts.isImportDeclaration(node) ? node.importClause : node;
            const bindings = ts.isImportDeclaration(node)
                ? clause?.namedBindings
                : node.exportClause;
            if (pkg === "@gravity-ui/icons" && bindings && ts.isNamedImports(bindings)) {
                for (const item of bindings.elements) icons.add(item.name.text);
            } else if (pkg && !clause?.isTypeOnly) {
                if (rule.packages.test(pkg) && !(owner && pkg.startsWith("@mantine/dates")))
                    report(node, pkg);
                else if (bindings && (ts.isNamedImports(bindings) || ts.isNamedExports(bindings))) {
                    for (const item of bindings.elements) {
                        const name = (item.propertyName ?? item.name).text;
                        if (!item.isTypeOnly && primitive(name)) report(item, name);
                    }
                }
            }
        } else if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
            const tag = node.tagName.getText(file);
            if (!icons.has(tag) && primitive(tag.split(".").at(-1))) report(node, tag);
        } else if (ts.isJsxAttribute(node)) {
            attribute(node, node.name.getText(file), literal(node.initializer));
        } else if (ts.isCallExpression(node)) {
            const call = node.expression.getText(file).split(".").at(-1);
            const name = literal(node.arguments[0]);
            if ((call === "require" || call === "import") && name && rule.packages.test(name))
                report(node, name);
            if (call === "createElement") {
                if (name && primitive(name)) report(node, name);
                const props = node.arguments[1];
                if (props && ts.isObjectLiteralExpression(props))
                    for (const prop of props.properties) {
                        if (ts.isPropertyAssignment(prop))
                            attribute(prop, prop.name.text, literal(prop.initializer));
                    }
            }
        }
        ts.forEachChild(node, visit);
    }
    visit(file);
    return errors;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const kind = process.argv[2];
    if (!Object.hasOwn(rules, kind)) throw new Error("Expected select or calendar");
    const paths = readdirSync("web/src", { recursive: true })
        .filter(
            (path) =>
                /\.[cm]?[jt]sx?$/.test(path) &&
                !/(^|\/)(__tests__|test)\/|\.(test|spec|d)\.[jt]sx?$/.test(path),
        )
        .sort();
    const errors = paths.flatMap((path) =>
        scan(kind, `web/src/${path}`, readFileSync(`web/src/${path}`, "utf8")),
    );
    for (const error of errors) console.error(error);
    console.log(`shared-${kind}: ${paths.length} files, ${errors.length} violations`);
    if (errors.length) process.exitCode = 1;
}
