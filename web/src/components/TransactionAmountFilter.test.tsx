import { useState } from "react";
import { expect, it, vi } from "vitest";
import { act, fireEvent, renderUI, screen, waitFor } from "../test/render.jsx";
import TransactionAmountFilter, { type AmountRange } from "./TransactionAmountFilter.jsx";

function Filter({
    initial = [10000, 50000],
    bounds = [0, 100000],
}: {
    initial?: AmountRange;
    bounds?: [number, number];
}) {
    const [range, setRange] = useState<AmountRange>(initial);
    return (
        <TransactionAmountFilter
            bounds={bounds}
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
        const capture = vi.fn();
        thumb.setPointerCapture = capture;
        expect(fireEvent.pointerDown(thumb, { clientX: from, shiftKey: true, pointerId: 1 })).toBe(
            false,
        );
        expect(capture).toHaveBeenCalledWith(1);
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

it("starts symmetric dragging from the full scale when both bounds are open", async () => {
    const { user } = renderUI(<Filter initial={[null, null]} />);
    await user.click(screen.getByTitle("Filter by amount"));
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("");
    const thumb = screen.getByRole("slider", { name: "Minimum amount slider" });
    thumb.setPointerCapture = vi.fn();
    fireEvent.pointerDown(thumb, { clientX: 0, shiftKey: true, pointerId: 1 });
    expect(thumb).toHaveFocus();
    fireEvent.pointerMove(thumb, { clientX: 120, pointerId: 1 });
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("100.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("900.00");
    fireEvent.pointerUp(thumb, { pointerId: 1 });
});

it("keeps integer kopecks and the midpoint when an odd-width range closes", async () => {
    const { user } = renderUI(<Filter initial={[10001, 50000]} />);
    await user.click(screen.getByTitle("Filter by amount"));
    const thumb = screen.getByRole("slider", { name: "Minimum amount slider" });
    thumb.setPointerCapture = vi.fn();
    fireEvent.pointerDown(thumb, { clientX: 120, shiftKey: true, pointerId: 1 });
    fireEvent.pointerMove(thumb, { clientX: 720, pointerId: 1 });
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("300.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("300.01");
    fireEvent.pointerUp(thumb, { pointerId: 1 });
});

it("keeps extreme signed bounds ordered when Shift closes them around a half-kopeck midpoint", async () => {
    const { user } = renderUI(
        <Filter
            initial={[Number.MIN_SAFE_INTEGER + 2, Number.MAX_SAFE_INTEGER - 1]}
            bounds={[Number.MIN_SAFE_INTEGER, Number.MAX_SAFE_INTEGER]}
        />,
    );
    await user.click(screen.getByTitle("Filter by amount"));
    const thumb = screen.getByRole("slider", { name: "Minimum amount slider" });
    thumb.setPointerCapture = vi.fn();
    fireEvent.pointerDown(thumb, { clientX: 0, shiftKey: true, pointerId: 1 });
    fireEvent.pointerMove(thumb, { clientX: 1200, pointerId: 1 });
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("0.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("0.01");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.pointerUp(thumb, { pointerId: 1 });
});

it.each([
    [-50000, -10000, 50000, "-500.00", "900.00"],
    [20000, 30000, 50000, "200.00", "600.00"],
])(
    "clamps symmetric expansion with a nonzero scale minimum of %i",
    async (min, from, to, lower, upper) => {
        const { user } = renderUI(<Filter initial={[from, to]} bounds={[min, 100000]} />);
        await user.click(screen.getByTitle("Filter by amount"));
        const thumb = screen.getByRole("slider", { name: "Minimum amount slider" });
        thumb.setPointerCapture = vi.fn();
        fireEvent.pointerDown(thumb, { clientX: 600, shiftKey: true, pointerId: 1 });
        fireEvent.pointerMove(thumb, { clientX: -600, pointerId: 1 });
        expect(screen.getByLabelText("Minimum amount")).toHaveValue(lower);
        expect(screen.getByLabelText("Maximum amount")).toHaveValue(upper);
        fireEvent.pointerUp(thumb, { pointerId: 1 });
    },
);

it.each([
    [".01", "0.01"],
    ["-.01", "-0.01"],
])("accepts and restores the bare fractional amount %s", async (input, expected) => {
    const { user } = renderUI(<Filter initial={[null, null]} />);
    await user.click(screen.getByTitle("Filter by amount"));
    fireEvent.change(screen.getByLabelText("Minimum amount"), { target: { value: input } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.keyboard("{Escape}");
    await user.click(screen.getByTitle("Filter by amount"));
    expect(screen.getByLabelText("Minimum amount")).toHaveValue(expected);
});

it("keeps the shifted range symmetric inside a scale spanning both signs", async () => {
    const { user } = renderUI(<Filter initial={[-10000, 50000]} bounds={[-50000, 100000]} />);
    await user.click(screen.getByTitle("Filter by amount"));
    const thumb = screen.getByRole("slider", { name: "Maximum amount slider" });
    thumb.setPointerCapture = vi.fn();
    fireEvent.pointerDown(thumb, { clientX: 600, shiftKey: true, pointerId: 1 });
    fireEvent.pointerMove(thumb, { clientX: 560, pointerId: 1 });
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("-50.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("450.00");
    fireEvent.pointerUp(thumb, { pointerId: 1 });
});

it("does not capture a secondary-button Shift gesture", async () => {
    const { user } = renderUI(<Filter />);
    await user.click(screen.getByTitle("Filter by amount"));
    const thumb = screen.getByRole("slider", { name: "Minimum amount slider" });
    const capture = vi.fn();
    thumb.setPointerCapture = capture;
    expect(
        fireEvent.pointerDown(thumb, { clientX: 120, shiftKey: true, button: 2, pointerId: 1 }),
    ).toBe(true);
    expect(capture).not.toHaveBeenCalled();
    fireEvent.pointerMove(thumb, { clientX: 180, pointerId: 1 });
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("100.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("500.00");
});

it("moves only the selected thumb without Shift", async () => {
    const { user } = renderUI(<Filter />);
    await user.click(screen.getByTitle("Filter by amount"));
    const thumb = screen.getByRole("slider", { name: "Minimum amount slider" });
    expect(fireEvent.pointerDown(thumb, { clientX: 120, pointerId: 1 })).toBe(true);
    fireEvent.mouseDown(thumb, { clientX: 120 });
    fireEvent.mouseMove(document, { clientX: 180 });
    await waitFor(() => expect(screen.getByLabelText("Minimum amount")).toHaveValue("150.00"));
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("500.00");
    await act(async () => {
        fireEvent.mouseMove(document, { clientX: 900 });
        await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
    });
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("150.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("500.00");
    fireEvent.mouseUp(document);
});
it("uses the last applied lower bound when switching to Exact with an invalid draft", async () => {
    const { user } = renderUI(<Filter />);
    await user.click(screen.getByTitle("Filter by amount"));
    fireEvent.change(screen.getByLabelText("Minimum amount"), { target: { value: "1.234" } });
    await user.click(screen.getByText("Exact"));
    expect(screen.getByLabelText("Exact amount")).toHaveValue("100.00");
});
it.each([
    [null, null, ""],
    [null, 250, "2.50"],
] as const)("falls back to the applied range %s to %s", async (min, max, value) => {
    const { user } = renderUI(<Filter initial={[min, max]} />);
    await user.click(screen.getByTitle("Filter by amount"));
    fireEvent.change(screen.getByLabelText("Minimum amount"), { target: { value: "oops" } });
    await user.click(screen.getByText("Exact"));
    expect(screen.getByLabelText("Exact amount")).toHaveValue(value);
});

it.each(["Minimum amount", "Exact amount"])(
    "associates the validation message only with an invalid %s",
    async (name) => {
        const { user } = renderUI(<Filter />);
        await user.click(screen.getByTitle("Filter by amount"));
        if (name === "Exact amount") await user.click(screen.getByText("Exact"));
        const field = screen.getByLabelText(name);
        expect(field).not.toHaveAttribute("aria-errormessage");
        fireEvent.change(field, { target: { value: "1.234" } });
        expect(field).toHaveAttribute("aria-errormessage");
        if (name === "Minimum amount")
            expect(screen.getByLabelText("Maximum amount")).toHaveAttribute(
                "aria-errormessage",
                field.getAttribute("aria-errormessage"),
            );
    },
);
