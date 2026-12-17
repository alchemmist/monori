import { renderHook } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useLedgerMotion } from "./useLedgerMotion.js";

it("keeps the first transfer expanding when dismissing the demo banner exposes another row", () => {
    const body = document.createElement("tbody");
    Object.defineProperty(body, "clientWidth", { value: 1200 });
    const addRow = (index: number) => {
        const row = body.insertRow(index);
        row.className = "cat-row";
        return row;
    };
    const ref = { current: body };
    addRow(0);
    const last = addRow(1);
    const { rerender, unmount } = renderHook(
        ({ items, end }) => useLedgerMotion(ref, items, 0, end, 38),
        { initialProps: { items: [1, 2, 3], end: 2 } },
    );
    last.remove();
    const transfer = addRow(0);
    const animation = transfer.animate([]);
    const cancel = vi.spyOn(animation, "cancel");
    const animate = vi.spyOn(transfer, "animate").mockReturnValue(animation);
    const items = [0, 1, 2, 3];
    rerender({ items, end: 2 });
    addRow(2);
    rerender({ items, end: 3 });
    expect(animate).toHaveBeenCalledTimes(1);
    expect(cancel).not.toHaveBeenCalled();
    unmount();
    expect(cancel).toHaveBeenCalledOnce();
});

it.each([8, 9])("limits simultaneous row reveals for a filter adding %i rows", (count) => {
    const body = document.createElement("tbody");
    Object.defineProperty(body, "clientWidth", { value: 1200 });
    const ref = { current: body };
    const { rerender } = renderHook(
        (items: number[]) => useLedgerMotion(ref, items, 0, items.length, 38),
        { initialProps: Array<number>() },
    );
    const animate = vi.spyOn(HTMLElement.prototype, "animate");
    const items = Array.from({ length: count }, (_, i) => {
        body.insertRow().className = "cat-row";
        return i;
    });
    rerender(items);
    expect(animate).toHaveBeenCalledTimes(count === 8 ? 8 : 0);
    animate.mockClear();
    body.replaceChildren();
    rerender([]);
    expect(animate).toHaveBeenCalledTimes(count === 8 ? 8 : 0);
});

it("preserves column widths and removes interrupted exits when motion preferences change", () => {
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
    const events = new EventTarget();
    preference.addEventListener = events.addEventListener.bind(events);
    const remove = vi.spyOn(events, "removeEventListener");
    preference.removeEventListener = events.removeEventListener.bind(events);
    vi.spyOn(window, "matchMedia").mockReturnValue(preference);
    const table = document.createElement("table");
    const header = table.createTHead().insertRow();
    for (const width of [38, 65, 110]) {
        const th = document.createElement("th");
        vi.spyOn(th, "getBoundingClientRect").mockReturnValue(DOMRect.fromRect({ width }));
        header.append(th);
    }
    const body = table.createTBody();
    Object.defineProperty(body, "clientWidth", { value: 213 });
    const ref = { current: body };
    for (const text of ["first", "second"]) {
        const row = body.insertRow();
        row.className = "cat-row";
        row.insertCell().textContent = text;
        row.insertCell().colSpan = 2;
    }
    const { rerender, unmount } = renderHook(
        (items: number[]) => useLedgerMotion(ref, items, 0, items.length, 38),
        { initialProps: [1, 2] },
    );
    body.deleteRow(0);
    rerender([2]);
    const first = body.querySelector<HTMLTableRowElement>(".tx-row-exit")!;
    expect(first.cells[0]!.style.width).toBe("38px");
    expect(first.cells[1]!.style.width).toBe("175px");
    body.deleteRow(0);
    rerender([]);
    expect(first.parentNode).toBeNull();
    expect(body.rows).toHaveLength(1);
    expect(body.rows[0]).toHaveTextContent("second");
    events.dispatchEvent(new Event("change"));
    expect(body.rows).toHaveLength(0);
    unmount();
    expect(remove).toHaveBeenCalledWith("change", expect.any(Function));
});

it("opens a gap between stable rows, then collapses both exits onto the same boundary", () => {
    const body = document.createElement("tbody");
    Object.defineProperty(body, "clientWidth", { value: 500 });
    const ref = { current: body };
    const row = (index: number) => {
        const tr = body.insertRow(index);
        tr.className = "cat-row";
        tr.insertCell();
        return tr;
    };
    const first = row(0);
    const last = row(1);
    const { rerender } = renderHook(
        (items: number[]) => useLedgerMotion(ref, items, 4, 4 + items.length, 38),
        { initialProps: [1, 4] },
    );
    const stable = vi.spyOn(first, "animate");
    const moved = vi.spyOn(last, "animate");
    const second = row(1);
    const third = row(2);
    const entering = vi.spyOn(third, "animate");
    rerender([1, 2, 3, 4]);
    expect(stable).not.toHaveBeenCalled();
    expect(entering.mock.calls[0]?.[0]).toMatchObject([
        { transform: "translateY(-38px) scaleY(0)", opacity: 0 },
        { transform: "translateY(0px) scaleY(1)", opacity: 1 },
    ]);
    expect(moved.mock.calls[0]?.[0]).toMatchObject([
        { transform: "translateY(-76px) scaleY(1)", opacity: 1 },
        { opacity: 1 },
    ]);
    second.remove();
    third.remove();
    const animation = body.animate([]);
    const cancel = vi.spyOn(animation, "cancel");
    const exit = vi.spyOn(HTMLTableRowElement.prototype, "animate").mockReturnValue(animation);
    rerender([1, 4]);
    const ghosts = body.querySelectorAll<HTMLTableRowElement>(".tx-row-exit");
    expect(ghosts).toHaveLength(2);
    expect(ghosts[0]!.inert).toBe(true);
    expect(ghosts[0]!.style.top).toBe("190px");
    expect(ghosts[1]!.style.top).toBe("228px");
    expect(exit.mock.calls[1]?.[0]).toMatchObject([
        { opacity: 1 },
        { transform: "translateY(-38px) scaleY(0)", opacity: 0 },
    ]);
    animation.onfinish?.(
        Object.assign(new Event("finish"), { currentTime: null, timelineTime: null }),
    );
    expect(ghosts[1]!.parentElement).toBeNull();
    rerender([1]);
    expect(cancel).toHaveBeenCalledTimes(2);
});

it("does not animate sorting, scroll window changes or rows pushed past the window", () => {
    const body = document.createElement("tbody");
    Object.defineProperty(body, "clientWidth", { value: 500, configurable: true });
    const ref: { current: HTMLTableSectionElement | null } = { current: null };
    const items = Array.from({ length: 15 }, (_, i) => i);
    const { rerender } = renderHook(
        ({ start, end, rows }) => useLedgerMotion(ref, rows, start, end, 38),
        { initialProps: { start: 0, end: 10, rows: items } },
    );
    ref.current = body;
    for (let i = 0; i < 10; i++) body.insertRow().className = "cat-row";
    rerender({ start: 0, end: 10, rows: [...items] });
    const animate = vi.spyOn(HTMLElement.prototype, "animate");
    body.prepend(body.rows[9]!);
    rerender({ start: 0, end: 10, rows: [...items].reverse() });
    expect(animate).not.toHaveBeenCalled();
    body.rows[9]!.remove();
    body.insertRow(0).className = "cat-row";
    rerender({ start: 1, end: 11, rows: items });
    expect(animate).not.toHaveBeenCalled();
    body.rows[9]!.remove();
    body.insertRow(1).className = "cat-row";
    const expanded = [0, ...items];
    rerender({ start: 1, end: 11, rows: expanded });
    expect(animate).toHaveBeenCalledTimes(9);
    expect(body.querySelector(".tx-row-exit")).toBeNull();
    body.rows[1]!.remove();
    body.insertRow().className = "cat-row";
    rerender({ start: 1, end: 11, rows: items });
    expect(body.querySelectorAll(".tx-row-exit")).toHaveLength(1);
    Object.defineProperty(body, "clientWidth", { value: 0 });
    rerender({ start: 1, end: 12, rows: items });
    expect(body.querySelector(".tx-row-exit")).toBeNull();
});

it("animates a replacement even if the filtered row count stays the same", () => {
    const body = document.createElement("tbody");
    Object.defineProperty(body, "clientWidth", { value: 500 });
    const ref = { current: body };
    body.insertRow().className = "cat-row";
    body.insertRow().className = "cat-row";
    const { rerender } = renderHook((items: number[]) => useLedgerMotion(ref, items, 0, 2, 38), {
        initialProps: [1, 2],
    });
    body.deleteRow(1);
    const added = body.insertRow();
    added.className = "cat-row";
    const enter = vi.spyOn(added, "animate");
    rerender([1, 3]);
    expect(enter).toHaveBeenCalledOnce();
    expect(body.querySelectorAll(".tx-row-exit")).toHaveLength(1);
});
