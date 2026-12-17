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
