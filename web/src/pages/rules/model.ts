import { z } from "zod";
import { rulesRequest } from "../../api.js";
import { groupAmount, parseExactRub } from "../../format.js";
import { parseDateInput } from "../../components/useDateField.js";
const condition = z.object({
    field: z.string(),
    op: z.string(),
    value: z.string(),
    end: z.string().optional(),
});
export type Condition = z.infer<typeof condition>;
export type Group = { mode: "all" | "any"; nodes: (Group | Condition)[] };
const group: z.ZodType<Group> = z.lazy(() =>
    z.object({ mode: z.enum(["all", "any"]), nodes: z.array(z.union([condition, group])) }),
);
const documentSchema = z.object({
    version: z.literal(1),
    revision: z.number(),
    rules: z.array(
        z.object({
            id: z.string(),
            name: z.string(),
            enabled: z.boolean(),
            comment: z.string(),
            when: group,
            category: z.number(),
        }),
    ),
});
const previewSchema = z.object({
    token: z.string(),
    rows: z.array(
        z.object({
            id: z.number(),
            category: z.number().nullable(),
            hits: z.array(z.string()),
            tx: z
                .object({
                    description: z.string(),
                    date: z.string(),
                    amount: z.number().int(),
                    currency: z.string(),
                    account_id: z.number().int(),
                    category_id: z.number().nullable(),
                })
                .optional(),
            pending: z.boolean(),
            comment: z.string(),
        }),
    ),
});
export type Document = z.infer<typeof documentSchema>;
export type Rule = Document["rules"][number];
export type Preview = z.infer<typeof previewSchema>;
const summarySchema = z.object({
    total: z.number(),
    covered: z.number(),
    pending: z.number(),
    conflicts: z.number(),
    conflicting: z.array(z.string()),
    counts: z.record(z.string(), z.number()),
    suggestions: z.number(),
});
export type Summary = z.infer<typeof summarySchema>;
export const stats = () => rulesRequest("/summary", summarySchema);
export const read = () => rulesRequest("", documentSchema);
export const save = (doc: Document) => rulesRequest("", documentSchema, doc, "PUT");
export const preview = (doc: Document, scope: "all" | "pending" = "all") =>
    rulesRequest(scope === "pending" ? "/preview?pending=true" : "/preview", previewSchema, doc);
export const apply = (token: string, ids: number[]) =>
    rulesRequest("/apply", z.object({ updated: z.number() }), { token, ids });
export const blank = (): Condition => ({ field: "description", op: "contains", value: "" });
export function newRule(category: number, text = ""): Rule {
    return {
        id: crypto.randomUUID(),
        category,
        name: text,
        enabled: true,
        comment: "",
        when: { mode: "all", nodes: [{ ...blank(), value: text }] },
    };
}
export function replace(doc: Document, draft: Rule): Document {
    return {
        ...doc,
        rules: doc.rules.some((r) => r.id === draft.id)
            ? doc.rules.map((r) => (r.id === draft.id ? draft : r))
            : [...doc.rules, draft],
    };
}
function decimal(magnitude: string) {
    return magnitude
        .padStart(3, "0")
        .replace(/(\d{2})$/, ".$1")
        .replace(/^0+(?=\d)/, "");
}
export function previewAmount(amount: number, currency: string) {
    const value = decimal(String(Math.abs(amount))).replace(".", ",");
    return `${amount < 0 ? "-" : ""}${groupAmount(value)} ${currency.trim() || "(unknown currency)"}`;
}
export function amounts(g: Group, encode: boolean): Group {
    return {
        ...g,
        nodes: g.nodes.map((n) => {
            if ("nodes" in n) return amounts(n, encode);
            if (n.field !== "amount") return n;
            function convertAmount(value: string) {
                if (!value.trim()) return "";
                if (!encode) return decimal(value);
                const v = parseExactRub(value);
                return v === null || v < 0 ? "" : String(v);
            }
            return {
                ...n,
                value: convertAmount(n.value),
                end: n.op === "between" ? convertAmount(n.end ?? "") : "",
            };
        }),
    };
}
export function summary(g: Group): string {
    return g.nodes
        .map((n) => {
            if ("nodes" in n) return `(${summary(n)})`;
            const format = (value: string) => (n.field === "amount" ? decimal(value) : value);
            const range = n.op === "between" && n.end != null ? ` – ${format(n.end)}` : "";
            const unit = n.field === "amount" ? " (account currency)" : "";
            return `${n.field.replace("_", " ")} ${n.op} ${format(n.value)}${range}${unit}`;
        })
        .join(g.mode === "all" ? " AND " : " OR ");
}

export const activity = () =>
    rulesRequest(
        "/activity",
        z.array(
            z.object({
                id: z.number(),
                kind: z.enum(["rules.saved", "rules.applied", "rules.undone"]),
                at: z.string(),
                count: z.number(),
            }),
        ),
    );
export const undo = (id: number) =>
    rulesRequest(`/activity/${id}/undo`, z.object({ updated: z.number() }), {});

export const convert = (revision: number, entries: [number, string[]][]) =>
    rulesRequest("/convert", documentSchema, { revision, entries });
export function issue(n: Condition): string {
    const upper = n.op === "between" ? n.end : undefined;
    if (n.op === "year" && n.value === "0000") return "Use a year from 0001 to 9999.";
    if (invalidDate(n, upper)) return "Enter a valid date (dd.mm.yyyy).";
    if (
        n.field === "amount" &&
        [n.value, upper].some((v) => v != null && v.trim() !== "" && !/^\d+$/.test(v))
    )
        return "Enter a non-negative amount.";
    if (reversedRange(n, upper)) return "The upper bound must not be below the lower bound.";
    return "";
}
export function complete(group: Group): boolean {
    return group.nodes.every((n) =>
        "nodes" in n
            ? complete(n)
            : n.value.trim() !== "" &&
              (n.op !== "between" || Boolean(n.end)) &&
              (n.op !== "year" || /^\d{4}$/.test(n.value)) &&
              issue(n) === "",
    );
}

function invalidDate(n: Condition, upper: string | undefined) {
    return (
        n.field === "date" &&
        n.op !== "year" &&
        n.op !== "month" &&
        [n.value, upper].some((v) => v != null && (!v || parseDateInput(v) !== v))
    );
}

function reversedRange(n: Condition, upper: string | undefined) {
    return (
        upper != null &&
        upper !== "" &&
        (n.field === "amount" ? Number(upper) < Number(n.value) : upper < n.value)
    );
}
