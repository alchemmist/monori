import { useCategoryBoard } from "./useCategoryBoard.js";
import { type ReactNode } from "react";
import { Button } from "@mantine/core";
import RowMenu from "../ui/RowMenu.jsx";
import Tag from "../ui/Tag.jsx";
import { Plus } from "@gravity-ui/icons";
import { useStore } from "../store.js";
import { orderedGroups, categoriesByGroup } from "../categoryOrder.js";
import {
    CategoryEditDialog,
    CategoryDeleteDialog,
    GoalTargetDialog,
} from "../components/CategoryDialogs.jsx";
import { GroupEditDialog, GroupDeleteDialog } from "../components/GroupDialogs.jsx";
import "./categories.css";
import type { Category, CategoryGroup, ToastMessage } from "../types.js";
import type { RowMenuItem } from "../ui/RowMenu.js";

export default function CategoriesPage() {
    const {
        snapshot,
        moveCategory,
        dialog,
        setDialog,
        drag,
        boardRef,
        groups,
        firstGoalGroup,
        catsByGroup,
        txCountByCat,
        previewCats,
        shownGroups,
        startPress,
    } = useCategoryBoard();
    const notify = (toast: ToastMessage) => useStore.getState().notify(toast);

    const catMenu = (c: Category): RowMenuItem[] => {
        const isGoal = groups.find((g) => g.id === c.groupId)?.kind === "goal";
        return [
            { text: "Edit", action: () => setDialog({ type: "cat-edit", category: c }) },
            {
                text: c.archived
                    ? isGoal
                        ? "Open goal"
                        : "Unarchive"
                    : isGoal
                      ? "Close goal"
                      : "Archive",
                action: () => {
                    const action = c.archived
                        ? useStore.getState().patchCategory(c.id, {
                              archived: false,
                              ...(isGoal ? { goalStatus: "active" } : {}),
                          })
                        : isGoal
                          ? useStore.getState().archiveGoal(c.id)
                          : useStore.getState().patchCategory(c.id, { archived: true });
                    action.catch((e) =>
                        notify({
                            title: "Failed to update category",
                            theme: "danger",
                            content: String(e),
                        }),
                    );
                },
            },
            {
                text: "Delete",
                theme: "danger",
                action: () => setDialog({ type: "cat-delete", category: c }),
            },
        ];
    };

    const groupMenu = (g: CategoryGroup): RowMenuItem[] => [
        { text: "Rename & kind", action: () => setDialog({ type: "group-edit", group: g }) },
        {
            text: "Delete",
            theme: "danger",
            action: () => setDialog({ type: "group-delete", group: g }),
        },
    ];

    const renderCard = (c: Category) => (
        <div
            key={c.id}
            data-id={c.id}
            className={`kb-card${drag?.type === "card" && drag.id === c.id ? " kb-card_ghost" : ""}`}
            onPointerDown={(e) => startPress(e, { type: "card", id: c.id, el: e.currentTarget })}
        >
            <CardBody
                c={c}
                count={txCountByCat.get(c.id) ?? 0}
                menu={<RowMenu size="s" items={catMenu(c)} />}
            />
        </div>
    );

    const dragCat =
        drag?.type === "card" ? snapshot.categories.find((c) => c.id === drag.id) : null;
    const dragGroup = drag?.type === "col" ? groups.find((g) => g.id === drag.id) : null;

    function renderDragPreview() {
        // categoriesByGroup initializes an array for every group, even empty ones.
        const cards = dragGroup ? catsByGroup.get(dragGroup.id)! : [];
        return (
            drag && (
                <div className="kb-drag-layer" style={{ left: drag.x, top: drag.y, width: drag.w }}>
                    {dragCat && (
                        <div className="kb-card kb-card_clone">
                            <CardBody c={dragCat} count={txCountByCat.get(dragCat.id) ?? 0} />
                        </div>
                    )}
                    {dragGroup && (
                        <div className={`kb-col kb-col_clone kb-col_${dragGroup.kind}`}>
                            <div className="kb-col__head">
                                <span className="kb-col__name">{dragGroup.name}</span>
                                <Tag
                                    theme={
                                        dragGroup.kind === "income"
                                            ? "success"
                                            : dragGroup.kind === "goal"
                                              ? "info"
                                              : "danger"
                                    }
                                >
                                    {dragGroup.kind}
                                </Tag>
                                <span className="kb-col__count">{cards.length}</span>
                            </div>
                            <div className="kb-cards">
                                {cards.map((c) => (
                                    <div key={c.id} className="kb-card">
                                        <CardBody c={c} count={txCountByCat.get(c.id) ?? 0} />
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}
                </div>
            )
        );
    }
    return (
        <div className="fade-in">
            <div className="budget-toolbar">
                <h1 className="page-title" style={{ margin: 0 }}>
                    Categories
                </h1>
                <div style={{ flex: 1 }} />
                <NewGroupControl
                    onPick={(kind) => setDialog({ type: "group-edit", group: { kind } })}
                />
                <Button
                    variant="filled"
                    size="m"
                    onClick={() =>
                        groups[0] &&
                        setDialog({ type: "cat-edit", category: { groupId: groups[0].id } })
                    }
                    disabled={groups.length === 0}
                    leftSection={<Plus width={14} height={14} />}
                >
                    New category
                </Button>
                {firstGoalGroup && (
                    <Button
                        variant="filled"
                        size="m"
                        onClick={() =>
                            setDialog({
                                type: "cat-edit",
                                category: { groupId: firstGoalGroup.id },
                            })
                        }
                        leftSection={<Plus width={14} height={14} />}
                    >
                        New goal
                    </Button>
                )}
            </div>

            <div className={`kb-board${drag ? " kb-board_dragging" : ""}`} ref={boardRef}>
                {shownGroups.map((g) => {
                    const cats = catsByGroup.get(g.id) ?? [];
                    const shown = previewCats(g.id);
                    const isGhost = drag?.type === "col" && drag.id === g.id;
                    return (
                        <div
                            key={g.id}
                            data-gid={g.id}
                            className={`kb-col kb-col_${g.kind}${isGhost ? " kb-col_ghost" : ""}`}
                        >
                            <div
                                className="kb-col__head"
                                onPointerDown={(e) =>
                                    startPress(e, { type: "col", id: g.id, el: e.currentTarget })
                                }
                            >
                                <span className="kb-col__name">{g.name}</span>
                                <Tag
                                    theme={
                                        g.kind === "income"
                                            ? "success"
                                            : g.kind === "goal"
                                              ? "info"
                                              : "danger"
                                    }
                                >
                                    {g.kind}
                                </Tag>
                                <span className="kb-col__count">{cats.length}</span>
                                <div style={{ marginLeft: "auto" }}>
                                    <RowMenu size="s" items={groupMenu(g)} />
                                </div>
                            </div>

                            <div className="kb-cards">{shown.map((c) => renderCard(c))}</div>

                            <button
                                className="kb-add-card"
                                onClick={() =>
                                    setDialog({ type: "cat-edit", category: { groupId: g.id } })
                                }
                            >
                                <Plus width={13} height={13} />
                                {g.kind === "goal" ? "Add goal" : "Add category"}
                            </button>
                        </div>
                    );
                })}

                <NewGroupColumn
                    onPick={(kind) => setDialog({ type: "group-edit", group: { kind } })}
                />
            </div>

            {renderDragPreview()}

            {dialog?.type === "cat-edit" && (
                <CategoryEditDialog
                    category={dialog.category}
                    groups={groups}
                    onClose={() => setDialog(null)}
                />
            )}
            {dialog?.type === "cat-delete" && (
                <CategoryDeleteDialog
                    category={dialog.category}
                    categories={snapshot.categories}
                    txCount={txCountByCat.get(dialog.category.id) ?? 0}
                    onClose={() => setDialog(null)}
                />
            )}
            {dialog?.type === "goal-target" && (
                <GoalTargetDialog
                    category={dialog.category}
                    onApply={(goal) => {
                        const latest = useStore.getState().snapshot!;
                        const latestGroups = orderedGroups(latest.groups);
                        const latestByGroup = categoriesByGroup(latest.categories, latestGroups);
                        const moved = latest.categories.find((c) => c.id === dialog.move.id)!;
                        const columns = new Map(
                            latestGroups.map((g) => [
                                g.id,
                                latestByGroup.get(g.id)!.filter((c) => c.id !== dialog.move.id),
                            ]),
                        );
                        const destination = columns.get(dialog.move.groupId)!;
                        destination.splice(
                            Math.min(dialog.move.index, destination.length),
                            0,
                            moved,
                        );
                        const orderedIds = latestGroups.flatMap((g) =>
                            (columns.get(g.id) ?? []).map((c) => c.id),
                        );
                        return moveCategory(dialog.move.id, dialog.move.groupId, orderedIds, {
                            ...goal,
                            goalStatus: "active",
                        });
                    }}
                    onClose={() => setDialog(null)}
                />
            )}
            {dialog?.type === "group-edit" && (
                <GroupEditDialog group={dialog.group} onClose={() => setDialog(null)} />
            )}
            {dialog?.type === "group-delete" && (
                <GroupDeleteDialog
                    group={dialog.group}
                    catCount={catsByGroup.get(dialog.group.id)!.length}
                    onClose={() => setDialog(null)}
                />
            )}
        </div>
    );
}

function CardBody({ c, count, menu }: { c: Category; count: number; menu?: ReactNode }) {
    const isGoal = c.goalTarget != null;
    function renderGoal() {
        return (
            c.goalTarget != null && (
                <div className="kb-card__goal">
                    Target {Math.round(c.goalTarget / 100).toLocaleString("ru-RU")} ₽
                    {c.goalTargetDate == null || c.goalTargetDate === ""
                        ? ""
                        : ` · ${c.goalTargetDate}`}
                </div>
            )
        );
    }
    return (
        <>
            <div className="kb-card__top">
                <span className="kb-card__name">{c.name}</span>
                {isGoal ? (
                    <Tag theme={c.archived ? "warning" : "success"}>
                        {c.archived ? "closed" : "open"}
                    </Tag>
                ) : (
                    c.archived && <Tag theme="warning">arch</Tag>
                )}
                <span className="kb-card__usage" title={`${count} transactions`}>
                    {count}
                </span>
                {menu != null && menu !== false && <div className="kb-card__menu">{menu}</div>}
            </div>
            {c.keywords !== "" && (
                <div className="kb-card__kw">
                    {c.keywords
                        .split("|")
                        .filter((keyword) => keyword !== "")
                        .join(", ")}
                </div>
            )}
            {renderGoal()}
        </>
    );
}

// hover splits the control into a green Income / red Expense half; clicking a
// half starts a new group of that kind
function NewGroupControl({ onPick }: { onPick: (kind: string) => void }) {
    return (
        <div className="kb-newgroup" title="Create a group">
            <span className="kb-newgroup__label">
                <Plus width={14} height={14} /> New group
            </span>
            <button
                className="kb-newgroup__half kb-newgroup__half_income"
                onClick={() => onPick("income")}
            >
                Income
            </button>
            <button
                className="kb-newgroup__half kb-newgroup__half_expense"
                onClick={() => onPick("expense")}
            >
                Expense
            </button>
            <button
                className="kb-newgroup__half kb-newgroup__half_goal"
                onClick={() => onPick("goal")}
            >
                Goals
            </button>
        </div>
    );
}

function NewGroupColumn({ onPick }: { onPick: (kind: string) => void }) {
    return (
        <div className="kb-col kb-col_add">
            <span className="kb-col_add__label">
                <Plus width={14} height={14} /> New group
            </span>
            <button
                className="kb-col_add__half kb-col_add__half_income"
                onClick={() => onPick("income")}
            >
                <Plus width={13} height={13} /> Income group
            </button>
            <button
                className="kb-col_add__half kb-col_add__half_expense"
                onClick={() => onPick("expense")}
            >
                <Plus width={13} height={13} /> Expense group
            </button>
            <button
                className="kb-col_add__half kb-col_add__half_goal"
                onClick={() => onPick("goal")}
            >
                <Plus width={13} height={13} /> Goals group
            </button>
        </div>
    );
}
