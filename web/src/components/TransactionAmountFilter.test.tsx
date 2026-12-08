import { useState } from "react";
import { expect, it, vi } from "vitest";
import { fireEvent, renderUI, screen, waitFor } from "../test/render.jsx";
import TransactionAmountFilter, { type AmountRange } from "./TransactionAmountFilter.jsx";

function Filter({ initial = [10000, 50000] }: { initial?: AmountRange }) {
    const [range, setRange] = useState<AmountRange>(initial);
    return (
        <TransactionAmountFilter
            bounds={[0, 100000]}
            range={range}
            onRangeChange={setRange}
            count={0}
            total={0}
        />
    );
}

it.each([
    [0, 120, 180, "150.00", "450.00"],
    [0, 120, 60, "50.00", "550.00"],
    [1, 600, 540, "150.00", "450.00"],
    [1, 600, 660, "50.00", "550.00"],
    [0, 120, -480, "0.00", "600.00"],
    [1, 600, 1200, "0.00", "600.00"],
    [0, 120, 720, "300.00", "300.00"],
    [1, 600, 0, "300.00", "300.00"],
])(
    "shift-drags thumb %i from %i to %i while keeping the midpoint",
    async (index, from, to, min, max) => {
        const { user } = renderUI(<Filter />);
        await user.click(screen.getByTitle("Filter by amount"));
        const thumb = screen.getAllByRole("slider")[index]!;
        thumb.setPointerCapture = vi.fn();
        fireEvent.pointerDown(thumb, { clientX: from, shiftKey: true, pointerId: 1 });
        fireEvent.pointerMove(thumb, { clientX: to, pointerId: 1 });
        expect(screen.getByLabelText("Minimum amount")).toHaveValue(min);
        expect(screen.getByLabelText("Maximum amount")).toHaveValue(max);
        fireEvent.pointerUp(thumb, { pointerId: 1 });
        fireEvent.pointerMove(thumb, { clientX: from, pointerId: 1 });
        expect(screen.getByLabelText("Minimum amount")).toHaveValue(min);
        expect(screen.getByLabelText("Maximum amount")).toHaveValue(max);
    },
);

it("clamps symmetric expansion at the upper limit", async () => {
    const { user } = renderUI(<Filter initial={[50000, 90000]} />);
    await user.click(screen.getByTitle("Filter by amount"));
    const thumb = screen.getByRole("slider", { name: "Minimum amount slider" });
    thumb.setPointerCapture = vi.fn();
    fireEvent.pointerDown(thumb, { clientX: 600, shiftKey: true, pointerId: 1 });
    fireEvent.pointerMove(thumb, { clientX: 0, pointerId: 1 });
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("400.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("1000.00");
    fireEvent.pointerCancel(thumb, { pointerId: 1 });
});

it("moves only the selected thumb without Shift", async () => {
    const { user } = renderUI(<Filter />);
    await user.click(screen.getByTitle("Filter by amount"));
    const thumb = screen.getByRole("slider", { name: "Minimum amount slider" });
    fireEvent.pointerDown(thumb, { clientX: 120, pointerId: 1 });
    fireEvent.mouseDown(thumb, { clientX: 120 });
    fireEvent.mouseMove(document, { clientX: 180 });
    await waitFor(() => expect(screen.getByLabelText("Minimum amount")).toHaveValue("150.00"));
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("500.00");
    fireEvent.mouseUp(document);
});
