export { CategoryDeleteDialog } from "./CategoryDeleteDialog.jsx";
import { useRef, useState } from "react";
import { Button, Checkbox } from "@mantine/core";
import { api } from "../api.js";
import { DateField } from "./TransactionDateFilter.jsx";
import { useDateField } from "./useDateField.js";
import { isDemo, useStore } from "../store.js";
import AppDialog from "../ui/AppDialog.jsx";
import { FSelect, FTextInput } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import type { Category, CategoryGroup, CategoryPatch } from "../types.js";

const words = (value: string) =>
    value
        .toLowerCase()
        .split("|")
        .map((word) => word.trim())
        .filter(Boolean);

type HistoryPreview = Awaited<ReturnType<typeof api.keywordHistory>> & { id: number };

export function CategoryEditDialog({
    category,
    groups,
    onClose,
}: {
    category: Partial<Category>;
    groups: CategoryGroup[];
    onClose: () => void;
}) {
    const { patchCategory, createCategory, notify } = useStore();
    const categoryId = category.id;
    const isNew = categoryId == null;
    const [name, setName] = useState(category.name ?? "");
    const [groupId, setGroupId] = useState(String(category.groupId));
    const [keywords, setKeywords] = useState(category.keywords ?? "");
    const [goalTarget, setGoalTarget] = useState(
        category.goalTarget == null || category.goalTarget === 0
            ? ""
            : String(category.goalTarget / 100),
    );
    const dateField = useDateField(category.goalTargetDate ?? "");
    const goalTargetDate = dateField.value;
    const [busy, setBusy] = useState(false);
    const goalGroup = groups.find((g) => String(g.id) === groupId)?.kind === "goal";
    const targetKopecks = Math.round(Number(goalTarget.replace(",", ".")) * 100);

    const [preview, setPreview] = useState<HistoryPreview | null>(null);
    const [retryId, setRetryId] = useState<number | null>(null);
    const [includeConflicts, setIncludeConflicts] = useState(false);
    const [overwrite, setOverwrite] = useState(false);
    const previous = new Set(words(category.keywords ?? ""));
    const added = words(keywords).some((word) => !previous.has(word));
    function keywordChanges() {
        return (
            keywords === category.keywords &&
            groupId === String(category.groupId) &&
            name === category.name
        );
    }

    const saved = keywordChanges();

    const showHistory = async (id: number) => {
        setBusy(true);
        try {
            setPreview({ id, ...(await api.keywordHistory(id)) });
            setRetryId(null);
        } catch (e) {
            notify({
                title: "Could not preview saved keywords",
                theme: "danger",
                content: String(e),
            });
            setRetryId(id);
        } finally {
            setBusy(false);
        }
    };

    const confirmHistory = async (selection: HistoryPreview) => {
        setBusy(true);
        try {
            await api.keywordHistory(selection.id, {
                token: selection.token,
                overwrite,
                includeConflicts,
            });
            const error = await useStore.getState().load({ preserveView: true });
            if (error !== null)
                notify({
                    title: "History updated. Reload to see changes.",
                    theme: "danger",
                    content: error,
                });
            onClose();
        } catch (e) {
            notify({ title: "Could not update history", theme: "danger", content: String(e) });
            setOverwrite(false);
            setIncludeConflicts(false);
            setRetryId(selection.id);
        } finally {
            setBusy(false);
        }
    };

    if (retryId !== null) {
        return (
            <AppDialog
                title="History unavailable"
                onClose={onClose}
                cancelText="Close"
                applyText="Preview again"
                applyLoading={busy}
                onApply={() => void showHistory(retryId)}
            >
                <p>Your keywords are saved. Check the latest matches before applying changes.</p>
            </AppDialog>
        );
    }

    function historyDialog(preview: HistoryPreview) {
        const displayName = name.trim();
        const count = affectedTransactions(preview, overwrite, includeConflicts);
        return (
            <AppDialog
                title={`Apply keywords to history: ${displayName}`}
                onClose={onClose}
                cancelText="Skip"
                applyText={`Apply to ${count}`}
                applyDisabled={!count}
                applyLoading={busy}
                onApply={() => void confirmHistory(preview)}
            >
                <p>All years · All saved keywords: {keywords}</p>
                <ul>
                    <li>{preview.uncategorized} uncategorized</li>
                    <li>{preview.other} in other categories</li>
                    <li>
                        {preview.current} already in {displayName}
                    </li>
                </ul>
                {preview.conflicts.length > 0 && (
                    <>
                        <details>
                            <summary>Keyword conflicts: {preview.conflicts.length}</summary>
                            <p>
                                These transactions are included in the counts above but skipped by
                                default.
                            </p>
                            <div style={{ maxHeight: 180, overflowY: "auto" }}>
                                <table>
                                    <thead>
                                        <tr>
                                            <th>Transaction</th>
                                            <th>Matching categories</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {preview.conflicts.map((conflict) => (
                                            <tr key={conflict.id}>
                                                <td>{conflict.description}</td>
                                                <td>
                                                    {[displayName, ...conflict.categories].join(
                                                        ", ",
                                                    )}
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </details>
                        <Checkbox
                            disabled={busy}
                            checked={includeConflicts}
                            onChange={(event) => setIncludeConflicts(event.currentTarget.checked)}
                            label="Include conflicting transactions"
                        />
                    </>
                )}
                <Checkbox
                    disabled={busy || !preview.other}
                    checked={overwrite}
                    onChange={(event) => setOverwrite(event.currentTarget.checked)}
                    label="Also replace existing categories, including manual assignments"
                />
            </AppDialog>
        );
    }

    if (preview) return historyDialog(preview);

    function invalidInput() {
        return name.trim() === "" || (goalGroup && dateField.invalid);
    }

    const apply = async () => {
        if (invalidInput()) return;
        setBusy(true);
        try {
            let id = category.id;
            if (id == null) {
                id = await createCategory({
                    name: name.trim(),
                    groupId: +groupId,
                    keywords,
                    ...(goalGroup
                        ? {
                              goalTarget: targetKopecks,
                              goalTargetDate: goalTargetDate === "" ? null : goalTargetDate,
                          }
                        : {}),
                });
            } else {
                await patchCategory(id, {
                    name: name.trim(),
                    groupId: +groupId,
                    keywords,
                    ...(goalGroup ? { goalTarget: targetKopecks, goalTargetDate } : {}),
                });
            }
            if (added && !isDemo()) await showHistory(id);
            else onClose();
        } catch (e) {
            notify({
                title: isNew ? "Failed to create category" : "Failed to update category",
                theme: "danger",
                content: String(e),
            });
        } finally {
            setBusy(false);
        }
    };

    function renderFields() {
        return (
            <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
                <FTextInput
                    label="Name"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    autoFocus
                />
                <FSelect
                    label="Group"
                    value={groupId}
                    onChange={setGroupId}
                    data={groups.map((g) => ({ value: String(g.id), label: g.name }))}
                />
                <FTextInput
                    label="Keywords"
                    value={keywords}
                    onChange={(e) => setKeywords(e.target.value)}
                    placeholder="Substring|Another substring"
                />
                {!isDemo() && categoryId != null && previous.size > 0 && (
                    <Button
                        variant="subtle"
                        disabled={busy || !saved}
                        onClick={() => void showHistory(categoryId)}
                    >
                        Apply keywords to history
                    </Button>
                )}
                {goalGroup && (
                    <>
                        <FTextInput
                            label="Target, ₽"
                            value={goalTarget}
                            onChange={(e) => setGoalTarget(e.target.value)}
                            inputMode="decimal"
                        />
                        <DateField label="Deadline (optional)" field={dateField} />
                    </>
                )}
                <Txt tone="secondary" caption>
                    Keywords are matched against transaction descriptions during import, separated
                    by |. First matching category wins.
                </Txt>
            </div>
        );
    }
    return (
        <AppDialog
            title={isNew ? "New category" : `Edit ${category.name}`}
            onClose={onClose}
            applyText={isNew ? "Create" : "Save"}
            onApply={() => void apply()}
            applyLoading={busy}
            applyDisabled={
                !name.trim() || (goalGroup && (dateField.invalid || !(targetKopecks > 0)))
            }
        >
            {renderFields()}
        </AppDialog>
    );
}

export function GoalTargetDialog({
    category,
    onApply,
    onClose,
}: {
    category: Category;
    onApply: (goal: Pick<CategoryPatch, "goalTarget" | "goalTargetDate">) => Promise<void>;
    onClose: () => void;
}) {
    const [goalTarget, setGoalTarget] = useState("");
    const dateField = useDateField("");
    const goalTargetDate = dateField.value;
    const [busy, setBusy] = useState(false);
    const applyingRef = useRef(false);
    const targetKopecks = Math.round(Number(goalTarget.replace(",", ".")) * 100);
    const validTarget =
        !dateField.invalid && targetKopecks > 0 && Number.isSafeInteger(targetKopecks);

    const apply = async () => {
        if (!validTarget || applyingRef.current) return;
        applyingRef.current = true;
        setBusy(true);
        try {
            await onApply({
                goalTarget: targetKopecks,
                goalTargetDate: goalTargetDate || null,
            });
            onClose();
        } catch {
        } finally {
            applyingRef.current = false;
            setBusy(false);
        }
    };

    return (
        <AppDialog
            title={`Set a goal for ${category.name}`}
            onClose={onClose}
            applyText="Move"
            onApply={() => void apply()}
            applyLoading={busy}
            applyDisabled={busy || !validTarget}
        >
            <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
                <FTextInput
                    label="Target, ₽"
                    value={goalTarget}
                    onChange={(e) => setGoalTarget(e.target.value)}
                    inputMode="decimal"
                    autoFocus
                />
                <DateField label="Deadline (optional)" field={dateField} />
            </div>
        </AppDialog>
    );
}

function affectedTransactions(
    preview: HistoryPreview,
    overwrite: boolean,
    includeConflicts: boolean,
) {
    let count = preview.uncategorized + (overwrite ? preview.other : 0);
    if (!includeConflicts) {
        for (const conflict of preview.conflicts) {
            if (conflict.categoryId === null || (overwrite && conflict.categoryId !== preview.id))
                count -= 1;
        }
    }

    return count;
}
