import { z } from "zod";
import { rulesRequest } from "../../api.js";
import { parseExactRub } from "../../format.js";
const condition = z.object({ field: z.string(), op: z.string(), value: z.string() });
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
            pending: z.boolean(),
            comment: z.string(),
        }),
    ),
});
export type Document = z.infer<typeof documentSchema>;
export type Rule = Document["rules"][number];
export type Preview = z.infer<typeof previewSchema>;
export const read = () => rulesRequest("", documentSchema);
export const save = (doc: Document) => rulesRequest("", documentSchema, doc, "PUT");
export const preview = (doc: Document) => rulesRequest("/preview", previewSchema, doc);
export const apply = (token: string) =>
    rulesRequest("/apply", z.object({ updated: z.number() }), { token });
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
export function amounts(g: Group, encode: boolean): Group {
    return {
        ...g,
        nodes: g.nodes.map((n) => {
            if ("nodes" in n) return amounts(n, encode);
            if (n.field !== "amount") return n;
            const v = encode ? parseExactRub(n.value) : Number(n.value) / 100;
            return { ...n, value: v === null || v < 0 ? "" : String(v) };
        }),
    };
}
export function summary(g: Group): string {
    return g.nodes
        .map((n) =>
            "nodes" in n
                ? `(${summary(n)})`
                : `${n.field.replace("_", " ")} ${n.op} ${n.field === "amount" ? String(Number(n.value) / 100) + " ₽" : n.value}`,
        )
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
