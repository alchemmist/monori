import type { RuleContext } from "./RulesPage.jsx";
import type { Rule, Group } from "./model.js";

export const tone = (id: number): React.CSSProperties & { "--tone": string } => ({
    "--tone": `var(--m-chart-${(id % 12) + 1})`,
});
export const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
export const ruleName = (text: string, suffix = "") =>
    Array.from(text)
        .slice(0, 100 - suffix.length)
        .join("") + suffix;
function needsAmounts(group: Group): boolean {
    return group.nodes.some((n) => ("nodes" in n ? needsAmounts(n) : n.field === "amount"));
}

export function awaitingAmounts(draft: Rule | undefined, ready: boolean) {
    return !!draft && needsAmounts(draft.when) && !ready;
}
export function selectedTab(active: boolean, params: URLSearchParams) {
    return active ? (params.get("tab") ?? "All rules") : null;
}
export function legacyRules(
    snapshot: RuleContext,
    categories: RuleContext["categories"],
    converted: boolean,
) {
    const legacy = (converted ? [] : categories)
        .filter((c) => snapshot.groups.some((g) => g.id === c.groupId && g.kind !== "goal"))
        .sort((a, b) => a.sort - b.sort || a.id - b.id)
        .map((c): [number, string[]] => [
            c.id,
            c.keywords
                .split("|")
                .map((w) => w.trim().toLowerCase())
                .filter(Boolean),
        ])
        .filter(([, words]) => words.length > 0);
    return legacy;
}
export function categoryOptions(snapshot: RuleContext, categories: RuleContext["categories"]) {
    const options = snapshot.groups
        .map((g) => ({
            group: g.name,
            kind: g.kind,
            options: categories
                .filter((c) => c.groupId === g.id)
                .map((c) => ({ value: String(c.id), label: c.name })),
        }))
        .filter((g) => g.options.length);
    return options;
}
