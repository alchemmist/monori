import {
    useEffect,
    useLayoutEffect,
    useMemo,
    useRef,
    useState,
    type PointerEvent as ReactPointerEvent,
    type ReactNode,
} from "react";
import { Button } from "@mantine/core";
import RowMenu from "../ui/RowMenu.jsx";
import Tag from "../ui/Tag.jsx";
import { Plus } from "@gravity-ui/icons";
import { useStore, useBaseCurrency } from "../store.js";
import { effectiveTransactions } from "../engine/splits.js";
import { orderedGroups, categoriesByGroup } from "../categoryOrder.js";
import {
    CategoryEditDialog,
    CategoryDeleteDialog,
    GoalTargetDialog,
} from "../components/CategoryDialogs.jsx";
import { GroupEditDialog, GroupDeleteDialog } from "../components/GroupDialogs.jsx";
import { currencySymbol } from "../currencies.js";
import "./categories.css";
import type { Category, CategoryGroup, Id, ToastMessage } from "../types.js";
import type { RowMenuItem } from "../ui/RowMenu.js";

const DRAG_THRESHOLD = 5;
const EDGE = 80;
const EDGE_SPEED = 16;

type DragKind = "card" | "col";
interface DragVisual {
    type: DragKind;
    id: Id;
    x: number;
    y: number;
    w: number;
}
interface DragRuntime {
    type: DragKind;
    id: Id;
    dx: number;
    dy: number;
    px: number;
    py: number;
    raf: number;
}
interface PressInfo {
    type: DragKind;
    id: Id;
    el: HTMLElement;
    startX: number;
    startY: number;
}
type DropTarget = { groupId: Id; index: number } | { index: number };
type CategoryDialog =
    | { type: "cat-edit"; category: Partial<Category> & Pick<Category, "groupId"> }
    | { type: "cat-delete"; category: Category }
    | { type: "group-edit"; group: Partial<CategoryGroup> & Pick<CategoryGroup, "kind"> }
    | { type: "group-delete"; group: CategoryGroup }
    | {
          type: "goal-target";
          category: Category;
          move: { id: Id; groupId: Id; index: number };
      };
interface DragHandlers {
    onMove: (event: PointerEvent) => void;
    onUp: () => void;
    onKey: (event: KeyboardEvent) => void;
    endDrag: () => void;
}

export default function CategoriesPage() {
    const { snapshot, moveCategory, reorderGroups } = useStore();
    if (!snapshot) throw new Error("categories page requires a loaded snapshot");
    const [dialog, setDialog] = useState<CategoryDialog | null>(null);
    const [drag, setDrag] = useState<DragVisual | null>(null);
    const [over, setOver] = useState<DropTarget | null>(null);
    const boardRef = useRef<HTMLDivElement>(null);
    const pressRef = useRef<PressInfo | null>(null);
    const dragRef = useRef<DragRuntime | null>(null);
    const overRef = useRef<DropTarget | null>(null);
    const cardTopsRef = useRef(new Map<string, number>());
    const colLeftsRef = useRef(new Map<string, number>());
    const scrollRef = useRef({ winY: 0, boardX: 0 });
    const animsRef = useRef(new Map<string, Animation>());
    const handlersRef = useRef<DragHandlers>({
        onMove: () => undefined,
        onUp: () => undefined,
        onKey: () => undefined,
        endDrag: () => undefined,
    });

    // FLIP: slide cards (vertically) and columns (horizontally) from their previous
    // position to the new one so neighbours part smoothly as the live-reorder moves
    // them, instead of snapping. Deliberately:
    //  - any in-flight FLIP is cancelled BEFORE measuring, so a mid-animation
    //    transform can't compound into the next delta (that made cards fly apart
    //    on fast drags);
    //  - deltas caused purely by auto-scroll are subtracted out — without that,
    //    scrolling the board mid-drag makes every element fake-slide;
    //  - the dragged element's ghost is skipped so the drop slot moves instantly.
    useLayoutEffect(() => {
        const board = boardRef.current;
        if (board == null) return;
        for (const a of animsRef.current.values()) a.cancel();
        animsRef.current.clear();
        const cards = [...board.querySelectorAll<HTMLElement>(".kb-card[data-id]")];
        const cols = [...board.querySelectorAll<HTMLElement>(".kb-col[data-gid]")];
        const nextTops = new Map<string, number>();
        for (const el of cards) {
            const id = el.dataset["id"];
            if (id != null && id !== "") nextTops.set(id, el.getBoundingClientRect().top);
        }
        const nextLefts = new Map<string, number>();
        for (const el of cols) {
            const id = el.dataset["gid"];
            if (id != null && id !== "") nextLefts.set(id, el.getBoundingClientRect().left);
        }
        const winY = window.scrollY;
        const boardX = board.scrollLeft;
        const scrollDy = winY - scrollRef.current.winY;
        const scrollDx = boardX - scrollRef.current.boardX;
        if (drag?.type === "card") {
            for (const el of cards) {
                const id = el.dataset["id"];
                if (id == null || id === "") continue;
                const prev = cardTopsRef.current.get(id);
                const top = nextTops.get(id);
                if (prev == null || top == null || el.classList.contains("kb-card_ghost")) continue;
                const dy = prev - top - scrollDy;
                if (dy === 0) continue;
                const anim = el.animate(
                    [{ transform: `translateY(${dy}px)` }, { transform: "translateY(0)" }],
                    { duration: 150, easing: "ease" },
                );
                animsRef.current.set(`c${id}`, anim);
                anim.onfinish = () => animsRef.current.delete(`c${id}`);
            }
        }
        if (drag?.type === "col") {
            for (const el of cols) {
                const gid = el.dataset["gid"];
                if (gid == null || gid === "") continue;
                const prev = colLeftsRef.current.get(gid);
                const left = nextLefts.get(gid);
                if (prev == null || left == null || el.classList.contains("kb-col_ghost")) continue;
                const dx = prev - left - scrollDx;
                if (dx === 0) continue;
                const anim = el.animate(
                    [{ transform: `translateX(${dx}px)` }, { transform: "translateX(0)" }],
                    { duration: 170, easing: "ease" },
                );
                animsRef.current.set(`g${gid}`, anim);
                anim.onfinish = () => animsRef.current.delete(`g${gid}`);
            }
        }
        cardTopsRef.current = nextTops;
        colLeftsRef.current = nextLefts;
        scrollRef.current = { winY, boardX };
    });

    const groups = useMemo(() => orderedGroups(snapshot.groups), [snapshot.groups]);
    const firstGoalGroup = groups.find((g) => g.kind === "goal");

    const catsByGroup = useMemo(
        () => categoriesByGroup(snapshot.categories, groups),
        [snapshot.categories, groups],
    );

    const txCountByCat = useMemo(() => {
        const m = new Map<Id, number>();
        for (const t of effectiveTransactions(snapshot.transactions)) {
            if (t.categoryId != null) m.set(t.categoryId, (m.get(t.categoryId) ?? 0) + 1);
        }
        return m;
    }, [snapshot.transactions]);

    // live previews: the dragged card/column is spliced, as a dashed ghost slot,
    // into the hovered position — it acts as its own placeholder, parting the
    // neighbours right where it will land
    const previewCats = (groupId: Id): Category[] => {
        const base = catsByGroup.get(groupId) ?? [];
        if (drag?.type !== "card") return base;
        const list = base.filter((c) => c.id !== drag.id);
        if (!over || !("groupId" in over) || over.groupId !== groupId) return list;
        const moved = snapshot.categories.find((c) => c.id === drag.id);
        if (!moved) return list;
        const idx = Math.min(over.index, list.length);
        return [...list.slice(0, idx), moved, ...list.slice(idx)];
    };

    const shownGroups = useMemo(() => {
        if (drag?.type !== "col" || over?.index == null) return groups;
        const rest = groups.filter((g) => g.id !== drag.id);
        const moved = groups.find((g) => g.id === drag.id);
        if (!moved) return groups;
        const idx = Math.min(over.index, rest.length);
        return [...rest.slice(0, idx), moved, ...rest.slice(idx)];
    }, [groups, drag, over]);

    // ---- pointer-based drag & drop (cards and columns) ----
    // Hand-rolled on pointer events instead of native HTML5 DnD: the browser ghost,
    // frozen cursors and missing edge auto-scroll made the native version unpleasant.
    const startPress = (
        e: ReactPointerEvent<HTMLElement>,
        info: Omit<PressInfo, "startX" | "startY">,
    ) => {
        if (e.button !== 0) return;
        if (e.pointerType !== "mouse" && e.pointerType !== "pen") return;
        if (e.target instanceof Element && e.target.closest("button, a, input, [role='menuitem']"))
            return;
        e.preventDefault();
        pressRef.current = { ...info, startX: e.clientX, startY: e.clientY };
    };

    const cardDropIndex = (colEl: HTMLElement, clientY: number) => {
        const activeId = dragRef.current?.id;
        const els = [...colEl.querySelectorAll<HTMLElement>(".kb-card")].filter(
            (el) => +String(el.dataset["id"]) !== activeId,
        );
        for (let i = 0; i < els.length; i++) {
            const r = els[i]!.getBoundingClientRect();
            if (clientY < r.top + r.height / 2) return i;
        }
        return els.length;
    };

    const updateOver = (x: number, y: number) => {
        const d = dragRef.current;
        const board = boardRef.current;
        if (!d || !board) return;
        const cols = [...board.querySelectorAll<HTMLElement>(".kb-col[data-gid]")];
        if (!cols.length) return;
        if (d.type === "card") {
            let target: HTMLElement | null = null;
            let best = Infinity;
            for (const el of cols) {
                const r = el.getBoundingClientRect();
                const dist = x < r.left ? r.left - x : x > r.right ? x - r.right : 0;
                if (dist < best) {
                    best = dist;
                    target = el;
                }
            }
            if (!target) return;
            const cards = target.querySelector<HTMLElement>(".kb-cards");
            if (!cards) return;
            const groupId = +String(target.dataset["gid"]);
            const index = cardDropIndex(cards, y);
            const current = overRef.current;
            if (
                !current ||
                !("groupId" in current) ||
                current.groupId !== groupId ||
                current.index !== index
            ) {
                overRef.current = { groupId, index };
                setOver(overRef.current);
            }
        } else {
            const others = cols.filter((el) => +String(el.dataset["gid"]) !== d.id);
            let index = others.length;
            for (let i = 0; i < others.length; i++) {
                const r = others[i]!.getBoundingClientRect();
                if (x < r.left + r.width / 2) {
                    index = i;
                    break;
                }
            }
            if (overRef.current?.index !== index) {
                overRef.current = { index };
                setOver({ index });
            }
        }
    };

    const autoScrollTick = () => {
        const d = dragRef.current;
        if (!d) return;
        const board = boardRef.current;
        if (board) {
            const r = board.getBoundingClientRect();
            let moved = false;
            if (d.px < r.left + EDGE) {
                board.scrollLeft -= Math.ceil(((r.left + EDGE - d.px) / EDGE) * EDGE_SPEED);
                moved = true;
            } else if (d.px > r.right - EDGE) {
                board.scrollLeft += Math.ceil(((d.px - (r.right - EDGE)) / EDGE) * EDGE_SPEED);
                moved = true;
            }
            if (d.py < EDGE) {
                window.scrollBy(0, -12);
                moved = true;
            } else if (d.py > window.innerHeight - EDGE) {
                window.scrollBy(0, 12);
                moved = true;
            }
            if (moved) updateOver(d.px, d.py);
        }
        d.raf = requestAnimationFrame(autoScrollTick);
    };

    const beginDrag = (e: PointerEvent) => {
        const press = pressRef.current;
        if (!press) return;
        const src = press.type === "card" ? press.el : press.el.closest(".kb-col");
        if (!src) return;
        const r = src.getBoundingClientRect();
        dragRef.current = {
            type: press.type,
            id: press.id,
            dx: press.startX - r.left,
            dy: press.startY - r.top,
            px: e.clientX,
            py: e.clientY,
            raf: 0,
        };
        if (press.type === "card") {
            const cat = snapshot.categories.find((c) => c.id === press.id);
            if (!cat) return;
            const list = catsByGroup.get(cat.groupId) ?? [];
            overRef.current = {
                groupId: cat.groupId,
                index: Math.max(
                    0,
                    list.findIndex((c) => c.id === press.id),
                ),
            };
        } else {
            overRef.current = {
                index: Math.max(
                    0,
                    groups.findIndex((g) => g.id === press.id),
                ),
            };
        }
        setOver(overRef.current);
        setDrag({
            type: press.type,
            id: press.id,
            x: e.clientX - dragRef.current.dx,
            y: e.clientY - dragRef.current.dy,
            w: r.width,
        });
        document.body.classList.add("kb-grabbing");
        dragRef.current.raf = requestAnimationFrame(autoScrollTick);
    };

    const endDrag = () => {
        if (dragRef.current?.raf != null) cancelAnimationFrame(dragRef.current.raf);
        pressRef.current = null;
        dragRef.current = null;
        overRef.current = null;
        setDrag(null);
        setOver(null);
        document.body.classList.remove("kb-grabbing");
    };

    const onMove = (e: PointerEvent) => {
        const press = pressRef.current;
        if (press != null && dragRef.current == null) {
            if (Math.hypot(e.clientX - press.startX, e.clientY - press.startY) < DRAG_THRESHOLD)
                return;
            beginDrag(e);
        }
        const d = dragRef.current;
        if (!d) return;
        d.px = e.clientX;
        d.py = e.clientY;
        setDrag((p) => p && { ...p, x: e.clientX - d.dx, y: e.clientY - d.dy });
        updateOver(e.clientX, e.clientY);
    };

    const onUp = () => {
        const d = dragRef.current;
        const ov = overRef.current;
        if (d && ov) {
            if (d.type === "card" && "groupId" in ov) {
                const cols = new Map(
                    groups.map((g) => [
                        g.id,
                        (catsByGroup.get(g.id) ?? []).filter((c) => c.id !== d.id),
                    ]),
                );
                const moved = snapshot.categories.find((c) => c.id === d.id);
                const dest = cols.get(ov.groupId);
                if (moved && dest) {
                    dest.splice(Math.min(ov.index, dest.length), 0, moved);
                    const orderedIds = groups.flatMap((g) =>
                        (cols.get(g.id) ?? []).map((c) => c.id),
                    );
                    const destination = groups.find((g) => g.id === ov.groupId)!;
                    if (destination.kind === "goal" && (moved.goalTarget ?? 0) <= 0) {
                        setDialog({
                            type: "goal-target",
                            category: moved,
                            move: { id: d.id, groupId: ov.groupId, index: ov.index },
                        });
                    } else {
                        void moveCategory(d.id, ov.groupId, orderedIds);
                    }
                }
            } else {
                const ids = groups.map((g) => g.id).filter((id) => id !== d.id);
                ids.splice(Math.min(ov.index, ids.length), 0, d.id);
                void reorderGroups(ids);
            }
        }
        endDrag();
    };

    const onKey = (e: KeyboardEvent) => {
        if (e.key === "Escape" && dragRef.current) endDrag();
    };

    handlersRef.current = { onMove, onUp, onKey, endDrag };

    useEffect(() => {
        const move = (e: PointerEvent) => handlersRef.current.onMove(e);
        const up = () => handlersRef.current.onUp();
        const cancel = () => handlersRef.current.endDrag();
        const key = (e: KeyboardEvent) => handlersRef.current.onKey(e);
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", up);
        window.addEventListener("pointercancel", cancel);
        window.addEventListener("keydown", key);
        return () => {
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", up);
            window.removeEventListener("pointercancel", cancel);
            window.removeEventListener("keydown", key);
            handlersRef.current.endDrag();
        };
    }, []);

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

            {drag && (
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
                                <span className="kb-col__count">
                                    {(catsByGroup.get(dragGroup.id) ?? []).length}
                                </span>
                            </div>
                            <div className="kb-cards">
                                {(catsByGroup.get(dragGroup.id) ?? []).map((c) => (
                                    <div key={c.id} className="kb-card">
                                        <CardBody c={c} count={txCountByCat.get(c.id) ?? 0} />
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}
                </div>
            )}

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
    const goalCurrency = currencySymbol(useBaseCurrency());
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
            {c.goalTarget != null && (
                <div className="kb-card__goal">
                    Target {Math.round(c.goalTarget / 100).toLocaleString("ru-RU")} {goalCurrency}
                    {c.goalTargetDate == null || c.goalTargetDate === ""
                        ? ""
                        : ` · ${c.goalTargetDate}`}
                </div>
            )}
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
