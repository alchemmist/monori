import { useMemo, useState } from "react";
import { useStore } from "../store.js";
import { orderedGroups, categoriesByGroup } from "../categoryOrder.js";
import AppDialog from "../ui/AppDialog.jsx";
import { FSelect } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import type { Category } from "../types.js";

export function CategoryDeleteDialog({
    category,
    categories,
    txCount,
    onClose,
}: {
    category: Category;
    categories: Category[];
    txCount: number;
    onClose: () => void;
}) {
    const { deleteCategory, mergeCategory, snapshot, notify } = useStore();
    if (!snapshot) throw new Error("Category deletion requires a loaded snapshot");
    const [target, setTarget] = useState("");
    const [busy, setBusy] = useState(false);
    const others = useMemo(
        () => categories.filter((c) => c.id !== category.id),
        [categories, category.id],
    );
    const into = others.find((c) => String(c.id) === target);

    // only same-kind groups are offered: moving an income category's history into
    // an expense one would silently flip its sign, and the server refuses it
    const sections = useMemo(() => {
        const groups = orderedGroups(snapshot.groups);
        const kind = groups.find((g) => g.id === category.groupId)?.kind;
        const same = groups.filter((g) => g.kind === kind);
        const byGroup = categoriesByGroup(others, same);
        return same
            .map((g) => ({
                id: g.id,
                group: g.name,
                kind: g.kind,
                options: (byGroup.get(g.id) ?? []).map((c) => ({
                    value: String(c.id),
                    label: c.name,
                })),
            }))
            .filter((s) => s.options.length > 0);
    }, [snapshot.groups, others, category.groupId]);

    // the delete is irreversible, so the dialog spells out what it will do to the
    // target rather than asking for a blind confirmation
    const addedKeywords = useMemo(() => {
        if (into == null) return [];
        const have = new Set(
            into.keywords
                .split("|")
                .map((k) => k.trim().toLowerCase())
                .filter((keyword) => keyword !== ""),
        );
        const seen = new Set<string>();
        return category.keywords
            .split("|")
            .map((k) => k.trim())
            .filter((k) => {
                const key = k.toLowerCase();
                if (k === "" || have.has(key) || seen.has(key)) return false;
                seen.add(key);
                return true;
            });
    }, [into, category.keywords]);

    const budgetMonths = useMemo(
        () => snapshot.budgets.filter((b) => b.categoryId === category.id).length,
        [snapshot.budgets, category.id],
    );

    // picking a target folds this category into that one — the endpoint that
    // carries the keywords and the monthly plan across with the spending
    const apply = async () => {
        setBusy(true);
        try {
            if (into != null) await mergeCategory(category.id, into.id);
            else await deleteCategory(category.id);
            onClose();
        } catch (e) {
            notify({ title: "Failed to delete category", theme: "danger", content: String(e) });
        } finally {
            setBusy(false);
        }
    };

    return (
        <AppDialog
            title={`Delete ${category.name}`}
            onClose={onClose}
            applyText="Delete"
            onApply={() => void apply()}
            applyLoading={busy}
            applyDanger
        >
            <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
                <Txt block>
                    {txCount > 0
                        ? `${txCount} transactions use this category. Where should they go?`
                        : "No transactions use this category."}
                </Txt>
                <FSelect
                    label="Move to"
                    value={target}
                    onChange={setTarget}
                    data={[{ value: "", label: "Leave uncategorized" }, ...sections]}
                    searchable
                />
                <ul className="cat-delete-plan">
                    {into != null ? (
                        <>
                            <li>
                                {txCount === 1
                                    ? `1 transaction moves to ${into.name}`
                                    : `${txCount} transactions move to ${into.name}`}
                            </li>
                            <li>
                                {addedKeywords.length
                                    ? `Keywords added to ${into.name}: ${addedKeywords.join(", ")}`
                                    : "No new keywords: the target already covers them"}
                            </li>
                            <li>
                                {budgetMonths
                                    ? `Budgets for ${budgetMonths} month${budgetMonths === 1 ? "" : "s"} are added to the target's plan`
                                    : "No budgets to carry over"}
                            </li>
                        </>
                    ) : (
                        <>
                            {txCount > 0 && (
                                <li>
                                    {txCount === 1
                                        ? "1 transaction is left without a category"
                                        : `${txCount} transactions are left without a category`}
                                </li>
                            )}
                            <li>
                                {budgetMonths
                                    ? `Budgets for ${budgetMonths} month${budgetMonths === 1 ? "" : "s"} are removed`
                                    : "No budget history to remove"}
                            </li>
                        </>
                    )}
                    <li>
                        <b>{category.name}</b> disappears. This cannot be undone.
                    </li>
                </ul>
                <Txt tone="secondary" caption>
                    Only categories of the same kind are offered — moving income history into an
                    expense category would flip its sign.
                </Txt>
            </div>
        </AppDialog>
    );
}
