import { useState } from "react";
import { act, fireEvent, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import useAmountField from "./useAmountField.js";

const NB = "\u00a0";

/** A minimal controlled money input wired to the hook the way the real amount
 * fields are: the ref for caret work, onChange for grouping. */
function Field({ initial = "", onValue }: { initial?: string; onValue?: (value: string) => void }) {
    const [v, setV] = useState(initial);
    const [, setTick] = useState(0);
    const set = (next: string) => {
        setV(next);
        onValue?.(next);
    };
    const { ref, onChange } = useAmountField(set);
    return (
        <>
            <input ref={ref} value={v} onChange={onChange} data-testid="amt" />
            <button type="button" data-testid="rerender" onClick={() => setTick((t) => t + 1)} />
        </>
    );
}

const edit = (input: HTMLInputElement, value: string, caret = value.length) => {
    fireEvent.change(input, { target: { value, selectionStart: caret, selectionEnd: caret } });
};

const inputElement = (element: HTMLElement): HTMLInputElement => {
    if (!(element instanceof HTMLInputElement)) throw new Error("expected an input element");
    return element;
};

describe("useAmountField untracked renders", () => {
    /** The restore effect runs after every render, but it must be a no-op until
     * onChange reports a tracked caret. A value that arrives programmatically —
     * a prefilled amount round-tripped from the store, or any parent re-render —
     * must leave the selection exactly where the browser keeps it. Removing the
     * null guard snaps the caret to the start of the field on those renders. */
    it("leaves the caret untouched on a prefilled, never-edited amount", () => {
        const initial = `1${NB}234,5`;
        const input = inputElement(render(<Field initial={initial} />).getByTestId("amt"));
        expect(input.value).toBe(initial);
        expect(input.selectionStart).toBe(initial.length);
    });

    it("does not yank a caret the user moved by hand on an unrelated re-render", () => {
        const onValue = vi.fn();
        const { getByTestId } = render(<Field onValue={onValue} />);
        const input = inputElement(getByTestId("amt"));
        edit(input, "1234567", 3);
        expect(input.value).toBe(`1${NB}234${NB}567`);
        expect(input.selectionStart).toBe(4);
        // the person clicks into the middle of the grouped digits; nothing is typed
        act(() => input.setSelectionRange(2, 2));
        // an unrelated parent render must not drag the selection anywhere
        fireEvent.click(getByTestId("rerender"));
        expect(input.value).toBe(`1${NB}234${NB}567`);
        expect(input.selectionStart).toBe(2);
    });

    it("still restores the tracked caret when a change does happen", () => {
        const input = inputElement(render(<Field />).getByTestId("amt"));
        edit(input, "1234567", 4);
        expect(input.selectionStart).toBe(5);
    });
});
