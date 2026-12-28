import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { act } from "@testing-library/react";
import { renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { useStore } from "../store.js";
import { CategoryDeleteDialog, CategoryEditDialog, GoalTargetDialog } from "./CategoryDialogs.jsx";
import { GroupDeleteDialog, GroupEditDialog } from "./GroupDialogs.jsx";

const groups = [
    { id: 1, name: "Income", kind: "income", sort: 1 },
    { id: 2, name: "Home", kind: "expense", sort: 2 },
];
const food = { id: 2, groupId: 2, name: "Food", keywords: "shop|cafe", sort: 1, archived: false };
const rent = { id: 3, groupId: 2, name: "Rent", keywords: "cafe|home", sort: 2, archived: false };

describe("category and group dialogs", () => {
    beforeEach(() => {
        resetStore();
        vi.spyOn(api, "keywordHistory").mockResolvedValue({
            token: "preview",
            conflicts: [],
            uncategorized: 2,
            other: 3,
            current: 1,
        });
        seed({
            groups,
            categories: [food, rent],
            budgets: [{ categoryId: 2, year: 2026, month: 1, amount: 100 }],
        });
    });

    it("requires a positive target when creating a goal", async () => {
        const goals = [{ id: 3, name: "Goals", kind: "goal", sort: 3 }];
        const { user } = renderUI(
            <CategoryEditDialog category={{ groupId: 3 }} groups={goals} onClose={vi.fn()} />,
        );
        await user.type(screen.getByLabelText("Name"), "Trip");
        const create = screen.getByRole("button", { name: "Create" });
        expect(create).toBeDisabled();
        await user.type(screen.getByLabelText("Target, ₽"), "150");
        expect(create).toBeEnabled();
    });

    it("creates a category from the edit form", async () => {
        const create = vi.spyOn(useStore.getState(), "createCategory").mockResolvedValue(4);
        const close = vi.fn();
        const { user } = renderUI(
            <CategoryEditDialog category={{ groupId: 2 }} groups={groups} onClose={close} />,
        );
        await user.type(screen.getByLabelText("Name"), "Transport");
        await user.type(screen.getByLabelText("Keywords"), "taxi|metro");
        await user.click(screen.getByRole("button", { name: "Create" }));
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith({
                name: "Transport",
                groupId: 2,
                keywords: "taxi|metro",
            }),
        );
        expect(api.keywordHistory).toHaveBeenCalledWith(4);
        expect(close).not.toHaveBeenCalled();
        await user.click(await screen.findByRole("button", { name: "Skip" }));
        expect(close).toHaveBeenCalled();
    });

    it("lists overlapping rules and requires both permissions for assigned conflicts", async () => {
        const conflicts = [null, rent.id, rent.id, food.id].map((categoryId, id) => ({
            id,
            categoryId,
            description: `Cafe ${id}`,
            categories: ["Rent", "Dining"],
        }));
        const preview = { token: "conflicts", conflicts, uncategorized: 2, other: 3, current: 1 };
        vi.mocked(api.keywordHistory).mockResolvedValue(preview);
        const { user } = renderUI(
            <CategoryEditDialog category={food} groups={groups} onClose={vi.fn()} />,
        );
        await user.click(screen.getByRole("button", { name: "Apply keywords to history" }));
        await user.click(await screen.findByText("Keyword conflicts: 4"));
        expect(screen.getByText("Cafe 0")).toBeVisible();
        expect(screen.getAllByText("Food, Rent, Dining")).toHaveLength(4);
        const include = screen.getByRole("checkbox", { name: "Include conflicting transactions" });
        const replace = screen.getByRole("checkbox", { name: /Also replace/ });
        expect(include).not.toBeChecked();
        expect(screen.getByRole("button", { name: "Apply to 1" })).toBeEnabled();
        await user.click(replace);
        expect(screen.getByRole("button", { name: "Apply to 2" })).toBeEnabled();
        await user.click(include);
        await user.click(replace);
        expect(screen.getByRole("button", { name: "Apply to 2" })).toBeEnabled();
        await user.click(replace);
        vi.mocked(api.keywordHistory).mockRejectedValueOnce(new Error("Matches changed"));
        await user.click(screen.getByRole("button", { name: "Apply to 5" }));
        expect(api.keywordHistory).toHaveBeenLastCalledWith(food.id, {
            token: "conflicts",
            overwrite: true,
            includeConflicts: true,
        });
        await user.click(await screen.findByRole("button", { name: "Preview again" }));
        expect(
            await screen.findByRole("checkbox", { name: "Include conflicting transactions" }),
        ).not.toBeChecked();
        expect(screen.getByRole("button", { name: "Apply to 1" })).toBeEnabled();
    });

    it("only replaces existing assignments after explicit confirmation", async () => {
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn();
        const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
        const { user } = renderUI(
            <CategoryEditDialog category={food} groups={groups} onClose={close} />,
        );
        await user.click(screen.getByRole("button", { name: "Apply keywords to history" }));
        expect(await screen.findByRole("button", { name: "Apply to 2" })).toBeEnabled();
        expect(screen.queryByText(/Keyword conflicts/)).not.toBeInTheDocument();
        await user.click(screen.getByRole("checkbox"));
        await user.click(screen.getByRole("button", { name: "Apply to 5" }));
        expect(api.keywordHistory).toHaveBeenLastCalledWith(2, {
            token: "preview",
            includeConflicts: false,
            overwrite: true,
        });
        expect(load).toHaveBeenCalledWith({ preserveView: true });
        expect(close).toHaveBeenCalledOnce();
        expect(notify).not.toHaveBeenCalled();
    });

    it("saves a rename without opening a history preview", async () => {
        vi.spyOn(useStore.getState(), "patchCategory").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(
            <CategoryEditDialog category={food} groups={groups} onClose={close} />,
        );
        await user.type(screen.getByLabelText("Name"), " delivery");
        expect(screen.getByRole("button", { name: "Apply keywords to history" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(close).toHaveBeenCalledOnce();
        expect(api.keywordHistory).not.toHaveBeenCalled();
    });

    it("retries a failed preview without creating the category twice", async () => {
        const create = vi.spyOn(useStore.getState(), "createCategory").mockResolvedValue(4);
        const notify = vi.spyOn(useStore.getState(), "notify");
        vi.mocked(api.keywordHistory).mockRejectedValueOnce(new Error("Offline"));
        const { user } = renderUI(
            <CategoryEditDialog category={{ groupId: 2 }} groups={groups} onClose={vi.fn()} />,
        );
        await user.type(screen.getByLabelText("Name"), "Transport");
        await user.type(screen.getByLabelText("Keywords"), "taxi");
        await user.click(screen.getByRole("button", { name: "Create" }));
        await user.click(await screen.findByRole("button", { name: "Preview again" }));
        expect(await screen.findByRole("button", { name: "Apply to 2" })).toBeEnabled();
        expect(notify).toHaveBeenCalledWith(expect.objectContaining({ content: "Error: Offline" }));
        expect(create).toHaveBeenCalledTimes(1);
        expect(api.keywordHistory).toHaveBeenLastCalledWith(4);
    });

    it("clears overwrite after stale matches and reports refresh errors separately", async () => {
        const notify = vi.spyOn(useStore.getState(), "notify");
        vi.spyOn(useStore.getState(), "load").mockResolvedValue("Offline");
        const { user } = renderUI(
            <CategoryEditDialog category={food} groups={groups} onClose={vi.fn()} />,
        );
        await user.click(screen.getByRole("button", { name: "Apply keywords to history" }));
        await user.click(await screen.findByRole("checkbox"));
        vi.mocked(api.keywordHistory).mockRejectedValueOnce(new Error("Matches changed"));
        await user.click(screen.getByRole("button", { name: "Apply to 5" }));
        await user.click(await screen.findByRole("button", { name: "Preview again" }));
        expect(notify).toHaveBeenCalledWith(
            expect.objectContaining({ content: "Error: Matches changed" }),
        );
        expect(await screen.findByRole("checkbox")).not.toBeChecked();
        await user.click(screen.getByRole("button", { name: "Apply to 2" }));
        expect(api.keywordHistory).toHaveBeenLastCalledWith(2, {
            token: "preview",
            includeConflicts: false,
            overwrite: false,
        });
        expect(notify).toHaveBeenCalledWith(expect.objectContaining({ content: "Offline" }));
    });

    it("disables history while a group change is unsaved", async () => {
        const { user } = renderUI(
            <CategoryEditDialog category={food} groups={groups} onClose={vi.fn()} />,
        );
        await user.click(screen.getByRole("button", { name: "GroupHome" }));
        await user.click(screen.getByRole("option", { name: "Income" }));
        expect(screen.getByRole("button", { name: "Apply keywords to history" })).toBeDisabled();
    });

    it("matches the server's lowercase comparison for distinct merchant names", async () => {
        vi.spyOn(useStore.getState(), "patchCategory").mockResolvedValue();
        const { user } = renderUI(
            <CategoryEditDialog
                category={{ ...food, keywords: "Straße" }}
                groups={groups}
                onClose={vi.fn()}
            />,
        );
        await user.type(screen.getByLabelText("Keywords"), "|Strasse");
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(api.keywordHistory).toHaveBeenCalledWith(food.id);
    });

    it("ignores case and whitespace edits without new keywords", async () => {
        vi.spyOn(useStore.getState(), "patchCategory").mockResolvedValue();
        const { user } = renderUI(
            <CategoryEditDialog category={food} groups={groups} onClose={vi.fn()} />,
        );
        await user.clear(screen.getByLabelText("Keywords"));
        await user.type(screen.getByLabelText("Keywords"), " SHOP | cafe | ");
        expect(screen.getByRole("button", { name: "Apply keywords to history" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(api.keywordHistory).not.toHaveBeenCalled();
    });

    it.each([
        { ...food, keywords: " | " },
        { groupId: 2, keywords: "shop" },
    ])("hides history without saved rules: %o", (category) => {
        renderUI(<CategoryEditDialog category={category} groups={groups} onClose={vi.fn()} />);
        expect(
            screen.queryByRole("button", { name: "Apply keywords to history" }),
        ).not.toBeInTheDocument();
    });

    it("does not offer server history in the demo", () => {
        const path = window.location.pathname;
        window.history.replaceState(null, "", "/demo");
        try {
            renderUI(<CategoryEditDialog category={food} groups={groups} onClose={vi.fn()} />);
            expect(
                screen.queryByRole("button", { name: "Apply keywords to history" }),
            ).not.toBeInTheDocument();
        } finally {
            window.history.replaceState(null, "", path);
        }
    });

    it("locks the preview button and checkbox during requests", async () => {
        const preview = {
            token: "token",
            conflicts: [{ id: 12, categoryId: rent.id, description: "Cafe", categories: ["Rent"] }],
            uncategorized: 1,
            other: 2,
            current: 0,
        };
        let finish: (() => void) | undefined;
        vi.mocked(api.keywordHistory).mockImplementation(
            () =>
                new Promise((resolve) => {
                    finish = () => resolve(preview);
                }),
        );
        vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
        const { user } = renderUI(
            <CategoryEditDialog category={food} groups={groups} onClose={vi.fn()} />,
        );
        const button = screen.getByRole("button", { name: "Apply keywords to history" });
        await user.click(button);
        expect(button).toBeDisabled();
        await act(async () => {
            finish?.();
        });
        await user.click(await screen.findByRole("button", { name: "Apply to 1" }));
        expect(screen.getByRole("checkbox", { name: /Also replace/ })).toBeDisabled();
        expect(screen.getByRole("checkbox", { name: /Include conflicting/ })).toBeDisabled();
        await act(async () => {
            finish?.();
        });
    });

    it("submits a goal once and closes only after persistence succeeds", async () => {
        let finish: (() => void) | undefined;
        const apply = vi.fn(
            () =>
                new Promise<void>((resolve) => {
                    finish = resolve;
                }),
        );
        const close = vi.fn();
        const { user } = renderUI(
            <GoalTargetDialog category={food} onApply={apply} onClose={close} />,
        );
        await user.type(screen.getByLabelText("Target, ₽"), "100");
        const move = screen.getByRole("button", { name: "Move" });

        act(() => {
            move.click();
            move.click();
        });

        expect(apply).toHaveBeenCalledExactlyOnceWith({ goalTarget: 10_000, goalTargetDate: null });
        expect(move).toBeDisabled();
        expect(close).not.toHaveBeenCalled();
        finish?.();
        await waitFor(() => expect(close).toHaveBeenCalledOnce());
        await waitFor(() => expect(move).toBeEnabled());
        await user.click(move);
        expect(apply).toHaveBeenCalledTimes(2);
    });

    it("keeps the goal dialog open and re-enables submit after persistence fails", async () => {
        const close = vi.fn();
        const { user } = renderUI(
            <GoalTargetDialog
                category={food}
                onApply={vi.fn().mockRejectedValue(new Error("offline"))}
                onClose={close}
            />,
        );
        await user.type(screen.getByLabelText("Target, ₽"), "100");
        await user.click(screen.getByRole("button", { name: "Move" }));

        await waitFor(() => expect(screen.getByRole("button", { name: "Move" })).toBeEnabled());
        expect(close).not.toHaveBeenCalled();
    });

    it("edits a category in the selected group and preserves its keyword text", async () => {
        vi.mocked(api.keywordHistory).mockResolvedValueOnce({
            token: "token",
            conflicts: [],
            uncategorized: 0,
            other: 0,
            current: 2,
        });
        const patch = vi.spyOn(useStore.getState(), "patchCategory").mockResolvedValue();
        const { user } = renderUI(
            <CategoryEditDialog category={food} groups={groups} onClose={vi.fn()} />,
        );
        await user.clear(screen.getByLabelText("Name"));
        await user.type(screen.getByLabelText("Name"), " Market ");
        await user.click(screen.getByRole("button", { name: "GroupHome" }));
        await user.click(screen.getByRole("option", { name: "Income" }));
        await user.clear(screen.getByLabelText("Keywords"));
        await user.type(screen.getByLabelText("Keywords"), "shop|market");
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() =>
            expect(patch).toHaveBeenCalledWith(2, {
                name: "Market",
                groupId: 1,
                keywords: "shop|market",
            }),
        );
        expect(await screen.findByRole("dialog")).toHaveAccessibleName(
            "Apply keywords to history: Market",
        );
        expect(screen.getByText("2 already in Market").textContent).toBe("2 already in Market");
        expect(screen.getByRole("checkbox")).toBeDisabled();
        expect(screen.getByRole("button", { name: "Apply to 0" })).toBeDisabled();
    });

    it("explains an uncategorized delete and invokes delete", async () => {
        const remove = vi.spyOn(useStore.getState(), "deleteCategory").mockResolvedValue();
        const { user } = renderUI(
            <CategoryDeleteDialog
                category={food}
                categories={[food]}
                txCount={2}
                onClose={vi.fn()}
            />,
        );
        expect(screen.getByText(/2 transactions are left without a category/)).toBeInTheDocument();
        expect(screen.getByText(/Budgets for 1 month are removed/)).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Delete" }));
        await waitFor(() => expect(remove).toHaveBeenCalledWith(2));
    });

    it.each([0, 2])(
        "explains a merge with %i budget months and overlapping keywords",
        async (months) => {
            seed({
                groups,
                categories: [food, rent],
                budgets: Array.from({ length: months }, (_, i) => ({
                    categoryId: 2,
                    year: 2026,
                    month: i + 1,
                    amount: 100,
                })),
            });
            const source = { ...food, keywords: "cafe" };
            const { user } = renderUI(
                <CategoryDeleteDialog
                    category={source}
                    categories={[source, rent]}
                    txCount={3}
                    onClose={vi.fn()}
                />,
            );
            if (months)
                expect(screen.getByText("Budgets for 2 months are removed")).toBeInTheDocument();
            await user.click(screen.getByRole("button", { name: /leave uncategorized/i }));
            await user.click(screen.getByText("Rent"));
            expect(screen.getByText("3 transactions move to Rent")).toBeInTheDocument();
            expect(screen.getByText(/No new keywords/)).toBeInTheDocument();
            expect(
                screen.getByText(months ? /Budgets for 2 months are added/ : /No budgets to carry/),
            ).toBeInTheDocument();
        },
    );

    it("merges into a same-kind target and spells out carried data", async () => {
        const merge = vi.spyOn(useStore.getState(), "mergeCategory").mockResolvedValue();
        const { user } = renderUI(
            <CategoryDeleteDialog
                category={food}
                categories={[food, rent]}
                txCount={1}
                onClose={vi.fn()}
            />,
        );
        await user.click(screen.getByRole("button", { name: /leave uncategorized/i }));
        await user.click(screen.getByText("Rent"));
        expect(screen.getByText(/1 transaction moves to Rent/)).toBeInTheDocument();
        expect(screen.getByText(/Budgets for 1 month are added/)).toBeInTheDocument();
        // "cafe" is already on Rent, so the irreversible merge adds "shop" and nothing else
        expect(screen.getByText("Keywords added to Rent: shop")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Delete" }));
        await waitFor(() => expect(merge).toHaveBeenCalledWith(2, 3));
    });

    it("does not offer an opposite-kind merge target", async () => {
        const salary = {
            id: 4,
            groupId: 1,
            name: "Salary",
            keywords: "pay",
            sort: 1,
            archived: false,
        };
        seed({ groups, categories: [food, salary], budgets: [] });
        const { user } = renderUI(
            <CategoryDeleteDialog
                category={food}
                categories={[food, salary]}
                txCount={0}
                onClose={vi.fn()}
            />,
        );
        await user.click(screen.getByRole("button", { name: /leave uncategorized/i }));
        expect(screen.queryByRole("option", { name: "Salary" })).not.toBeInTheDocument();
        expect(screen.getByText("No budget history to remove")).toBeInTheDocument();
        expect(screen.queryByText(/transactions are left/)).toBeNull();
    });

    it("edits groups and blocks deletion while categories remain", async () => {
        const patch = vi.spyOn(useStore.getState(), "patchGroup").mockResolvedValue();
        const { user } = renderUI(<GroupEditDialog group={groups[1]!} onClose={vi.fn()} />);
        await user.clear(screen.getByLabelText("Name"));
        await user.type(screen.getByLabelText("Name"), "House");
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() =>
            expect(patch).toHaveBeenCalledWith(2, { name: "House", kind: "expense" }),
        );
        const { user: blocker } = renderUI(
            <GroupDeleteDialog group={groups[1]!} catCount={1} onClose={vi.fn()} />,
        );
        expect(screen.getByText(/still holds 1 category/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
        await blocker.click(screen.getByRole("button", { name: "Delete" }));
    });

    it("creates an income group and closes only after the store resolves", async () => {
        const create = vi.spyOn(useStore.getState(), "createGroup").mockResolvedValue(5);
        const close = vi.fn();
        const { user } = renderUI(<GroupEditDialog group={{}} onClose={close} />);
        const apply = screen.getByRole("button", { name: "Create" });
        expect(apply).toBeDisabled();
        await user.type(screen.getByLabelText("Name"), " Paychecks ");
        await user.click(screen.getByText("Income"));
        await user.click(apply);
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith({ name: "Paychecks", kind: "income" }),
        );
        expect(close).toHaveBeenCalledOnce();
    });

    it("reports group mutation failures and keeps the dialog open", async () => {
        const notify = vi.spyOn(useStore.getState(), "notify");
        vi.spyOn(useStore.getState(), "patchGroup").mockRejectedValue(new Error("offline"));
        const close = vi.fn();
        const { user } = renderUI(<GroupEditDialog group={groups[1]!} onClose={close} />);
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Failed to update group", theme: "danger" }),
            ),
        );
        expect(close).not.toHaveBeenCalled();

        vi.spyOn(useStore.getState(), "deleteGroup").mockRejectedValue(new Error("offline"));
        renderUI(<GroupDeleteDialog group={groups[0]!} catCount={0} onClose={close} />);
        expect(screen.getByText(/group is empty and will be removed/)).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Delete" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Failed to delete group", theme: "danger" }),
            ),
        );
    });

    it("deletes an empty group", async () => {
        const remove = vi.spyOn(useStore.getState(), "deleteGroup").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(
            <GroupDeleteDialog group={groups[0]!} catCount={0} onClose={close} />,
        );
        await user.click(screen.getByRole("button", { name: "Delete" }));
        await waitFor(() => expect(remove).toHaveBeenCalledWith(1));
        expect(close).toHaveBeenCalledOnce();
    });
});
