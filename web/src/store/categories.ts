import { api } from "../api.js";
import type { ActionContext } from "./context.js";
import { mergeCategories } from "../mergeCategories.js";
import type { CategoryCreate, CategoryPatch, Id, Snapshot } from "../types.js";
import { SessionChangedError, type SessionStamp } from "./context.js";
export interface CategoryActions {
    createCategory: (body: CategoryCreate) => Promise<Id>;
    patchCategory: (id: Id, patch: CategoryPatch) => Promise<void>;
    archiveGoal: (id: Id) => Promise<void>;
    deleteCategory: (id: Id) => Promise<void>;
    mergeCategory: (id: Id, into: Id) => Promise<void>;
    moveCategory: (
        id: Id,
        toGroupId: Id,
        orderedIds: Id[],
        categoryPatch?: CategoryPatch,
    ) => Promise<void>;
    createGroup: (body: { name: string; kind: string }) => Promise<Id>;
    patchGroup: (id: Id, patch: { name?: string; kind?: string }) => Promise<void>;
    deleteGroup: (id: Id) => Promise<void>;
    reorderGroups: (orderedIds: Id[]) => Promise<void>;
}
function assertSavedCategoryDirection(snapshot: Snapshot, id: Id, kind: string | undefined) {
    const groupId = snapshot.categories.find((c) => c.id === id)?.groupId;
    const source = snapshot.groups.find((g) => g.id === groupId);
    if (kind != null && (source?.kind === "income") === (kind === "income")) return;
    if (snapshot.transfers.some((t) => t.outCategoryId === id || t.inCategoryId === id)) {
        throw new Error("Cannot change the direction of a category saved on a transfer");
    }
}

export function createCategoryActions({
    get,
    set,
    isDemo,
    requireSnapshot,
    sessionStamp,
    assertCurrentSession,
    chainedBudgetOperation,
}: ActionContext & {
    chainedBudgetOperation: <T>(stamp: SessionStamp, operation: () => Promise<T>) => Promise<T>;
}): CategoryActions {
    return {
        async createCategory(body) {
            const stamp = sessionStamp();
            const id = isDemo()
                ? Math.max(0, ...requireSnapshot(get().snapshot).categories.map((c) => c.id)) + 1
                : (await api.createCategory(body)).id;
            assertCurrentSession(stamp);
            const snapshot = requireSnapshot(get().snapshot);
            if (snapshot.categories.some((row) => row.id === id)) return id;
            const categories = [
                ...snapshot.categories,
                {
                    id,
                    groupId: body.groupId,
                    name: body.name,
                    keywords: body.keywords ?? "",
                    sort: 1e9,
                    archived: false,
                    ...(body.goalTarget != null
                        ? {
                              goalTarget: body.goalTarget,
                              goalStatus: "active",
                              goalTargetDate: body.goalTargetDate ?? null,
                          }
                        : {}),
                },
            ];
            set({ snapshot: { ...snapshot, categories } });
            return id;
        },

        async patchCategory(id, patch) {
            if (!isDemo()) await api.patchCategory(id, patch);
            const snapshot = requireSnapshot(get().snapshot);
            const targetGroup = snapshot.groups.find((g) => g.id === patch.groupId);
            if (isDemo() && patch.groupId != null)
                assertSavedCategoryDirection(snapshot, id, targetGroup?.kind);
            const movingToNonGoal = targetGroup != null && targetGroup.kind !== "goal";
            const categories = snapshot.categories.map((c) =>
                c.id === id
                    ? {
                          ...c,
                          ...(patch.name != null ? { name: patch.name } : {}),
                          ...(patch.groupId != null ? { groupId: patch.groupId } : {}),
                          ...(patch.keywords != null ? { keywords: patch.keywords } : {}),
                          ...(patch.archived != null ? { archived: patch.archived } : {}),
                          ...(patch.goalTarget != null ? { goalTarget: patch.goalTarget } : {}),
                          ...(patch.goalTargetDate != null
                              ? { goalTargetDate: patch.goalTargetDate }
                              : {}),
                          ...(patch.goalStatus != null ? { goalStatus: patch.goalStatus } : {}),
                          ...(movingToNonGoal &&
                          (c.goalTarget != null || c.goalTargetDate != null || c.goalStatus != null)
                              ? { goalTarget: null, goalTargetDate: null, goalStatus: null }
                              : {}),
                      }
                    : c,
            );
            set({ snapshot: { ...snapshot, categories } });
        },

        async archiveGoal(id) {
            if (!isDemo()) await api.archiveGoal(id);
            const snapshot = requireSnapshot(get().snapshot);
            const categories = snapshot.categories.map((c) =>
                c.id === id ? { ...c, archived: true, goalStatus: "archived" } : c,
            );
            set({ snapshot: { ...snapshot, categories } });
        },

        async deleteCategory(id) {
            if (!isDemo()) await api.deleteCategory(id);
            const snapshot = requireSnapshot(get().snapshot);
            set({
                snapshot: {
                    ...snapshot,
                    categories: snapshot.categories.filter((c) => c.id !== id),
                    budgets: snapshot.budgets.filter((b) => b.categoryId !== id),
                    transfers: snapshot.transfers.map((t) => {
                        const transfer = { ...t };
                        if (transfer.outCategoryId === id) transfer.outCategoryId = null;
                        if (transfer.inCategoryId === id) transfer.inCategoryId = null;
                        return transfer;
                    }),
                    transactions: snapshot.transactions.map((t) =>
                        t.categoryId === id ? { ...t, categoryId: null } : t,
                    ),
                },
            });
        },

        async mergeCategory(id, into) {
            if (!isDemo()) await api.mergeCategory(id, into);
            const snapshot = requireSnapshot(get().snapshot);
            if (isDemo()) {
                const groupId = snapshot.categories.find((c) => c.id === into)?.groupId;
                const target = snapshot.groups.find((g) => g.id === groupId);
                if (!target) return;
                assertSavedCategoryDirection(snapshot, id, target.kind);
            }
            set({ snapshot: mergeCategories(snapshot, id, into) });
        },

        /** Kanban drop: move a card to `toGroupId` and lay out every category by the
         *  global order in `orderedIds` (assigns 1..N to sort). Optimistic; the group
         *  change and the reorder are both persisted, then resynced on failure. */
        async moveCategory(id, toGroupId, orderedIds, categoryPatch = {}) {
            const snapshot = requireSnapshot(get().snapshot);
            const cat = snapshot.categories.find((c) => c.id === id);
            if (isDemo()) {
                const groupId = categoryPatch.groupId ?? toGroupId;
                const target = snapshot.groups.find((g) => g.id === groupId);
                assertSavedCategoryDirection(snapshot, id, target?.kind);
            }
            const groupChanged = cat != null && cat.groupId !== toGroupId;
            const sortById = new Map(orderedIds.map((cid, i) => [cid, i + 1]));
            const categories = snapshot.categories.map((c) => ({
                ...c,
                groupId: c.id === id ? toGroupId : c.groupId,
                ...(c.id === id ? categoryPatch : {}),
                sort: sortById.get(c.id) ?? c.sort,
            }));
            set({ snapshot: { ...snapshot, categories } });
            if (isDemo()) return;
            try {
                const stamp = sessionStamp();
                await chainedBudgetOperation(stamp, async () => {
                    const patchBody = cat
                        ? { ...(groupChanged ? { groupId: toGroupId } : {}), ...categoryPatch }
                        : {};
                    if (Object.keys(patchBody).length > 0) await api.patchCategory(id, patchBody);
                    assertCurrentSession(stamp);
                    await api.reorderCategories(orderedIds);
                });
            } catch (e) {
                if (e instanceof SessionChangedError) throw e;
                get().notify({
                    title: "Failed to move category",
                    theme: "danger",
                    content: String(e),
                });
                await get().load();
                throw e;
            }
        },

        async createGroup(body) {
            const stamp = sessionStamp();
            const id = isDemo()
                ? Math.max(0, ...requireSnapshot(get().snapshot).groups.map((g) => g.id)) + 1
                : (await api.createGroup(body)).id;
            assertCurrentSession(stamp);
            const snapshot = requireSnapshot(get().snapshot);
            if (snapshot.groups.some((row) => row.id === id)) return id;
            const groups = [
                ...snapshot.groups,
                { id, name: body.name, kind: body.kind, sort: 1e9 },
            ];
            set({ snapshot: { ...snapshot, groups } });
            return id;
        },

        async patchGroup(id, patch) {
            if (!isDemo()) await api.patchGroup(id, patch);
            const snapshot = requireSnapshot(get().snapshot);
            if (isDemo() && patch.kind != null) {
                for (const category of snapshot.categories) {
                    if (category.groupId === id)
                        assertSavedCategoryDirection(snapshot, category.id, patch.kind);
                }
            }
            const groups = snapshot.groups.map((g) => (g.id === id ? { ...g, ...patch } : g));
            set({ snapshot: { ...snapshot, groups } });
        },

        async deleteGroup(id) {
            if (!isDemo()) await api.deleteGroup(id);
            const snapshot = requireSnapshot(get().snapshot);
            set({ snapshot: { ...snapshot, groups: snapshot.groups.filter((g) => g.id !== id) } });
        },

        async reorderGroups(orderedIds) {
            const snapshot = requireSnapshot(get().snapshot);
            const sortById = new Map(orderedIds.map((gid, i) => [gid, i + 1]));
            const groups = snapshot.groups.map((g) => {
                const sort = sortById.get(g.id) ?? g.sort;
                return { ...g, ...(sort === undefined ? {} : { sort }) };
            });
            set({ snapshot: { ...snapshot, groups } });
            if (isDemo()) return;
            await chainedBudgetOperation(sessionStamp(), () => api.reorderGroups(orderedIds)).catch(
                async (e) => {
                    if (e instanceof SessionChangedError) return;
                    get().notify({
                        title: "Failed to reorder groups",
                        theme: "danger",
                        content: String(e),
                    });
                    await get().load();
                },
            );
        },
    };
}
