interface Axis {
    selector: string;
    attribute: string;
    edge: "left" | "top";
    translate: "translateX" | "translateY";
    ghost: string;
    duration: number;
}

const card: Axis = {
    selector: ".kb-card[data-id]",
    attribute: "data-id",
    edge: "top",
    translate: "translateY",
    ghost: "kb-card_ghost",
    duration: 150,
};
const column: Axis = {
    selector: ".kb-col[data-gid]",
    attribute: "data-gid",
    edge: "left",
    translate: "translateX",
    ghost: "kb-col_ghost",
    duration: 170,
};

// Measure in document/board coordinates so scrolling alone never moves a neighbour.
function measure(board: HTMLElement, axis: Axis, scroll: number) {
    const positions = new Map<string, number>();
    const elements = new Map<string, HTMLElement>();
    for (const element of board.querySelectorAll<HTMLElement>(axis.selector)) {
        const id = element.getAttribute(axis.attribute);
        if (id == null || id === "") continue;
        elements.set(id, element);
        positions.set(id, element.getBoundingClientRect()[axis.edge] + scroll);
    }
    return { positions, elements };
}

function slide(
    axis: Axis,
    previous: Map<string, number>,
    next: ReturnType<typeof measure>,
    active: Set<Animation>,
) {
    for (const [id, position] of next.positions) {
        const start = previous.get(id);
        const element = next.elements.get(id)!;
        if (start == null || start === position || element.classList.contains(axis.ghost)) continue;
        const animation = element.animate(
            [
                { transform: `${axis.translate}(${start - position}px)` },
                { transform: `${axis.translate}(0)` },
            ],
            { duration: axis.duration, easing: "ease" },
        );
        active.add(animation);
        animation.onfinish = () => active.delete(animation);
    }
}

export function createCategoryMotion() {
    let tops = new Map<string, number>();
    let lefts = new Map<string, number>();
    const active = new Set<Animation>();
    return (board: HTMLElement, drag?: "card" | "col") => {
        // Cancel before measuring: an in-flight transform would compound on fast drags.
        for (const animation of active) animation.cancel();
        active.clear();
        const cards = measure(board, card, window.scrollY);
        const columns = measure(board, column, board.scrollLeft);
        if (drag === "card") slide(card, tops, cards, active);
        if (drag === "col") slide(column, lefts, columns, active);
        tops = cards.positions;
        lefts = columns.positions;
    };
}
