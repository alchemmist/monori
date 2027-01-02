import { useState } from "react";
import { fireEvent, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import useAmountField from "./useAmountField.js";

const NB = " ";

/** A minimal controlled money input wired to the hook, exactly as the real
 * fields use it: the ref for caret work, onChange for grouping. */
function Field({ initial = "", onValue }: { initial?: string; onValue?: (value: string) => void }) {
    const [v, setV] = useState(initial);
    const set = (next: string) => {
        setV(next);
        onValue?.(next);
    };
    const { ref, onChange, inputMode } = useAmountField(set);
    return (
        <input ref={ref} value={v} inputMode={inputMode} onChange={onChange} data-testid="amt" />
    );
}

/** jsdom keeps a real value + selection on the node; drive the change the way
 * the browser would, with the caret sitting where the person left it. */
const edit = (input: HTMLInputElement, value: string, caret = value.length) => {
    fireEvent.change(input, { target: { value, selectionStart: caret, selectionEnd: caret } });
};

const inputElement = (element: HTMLElement): HTMLInputElement => {
    if (!(element instanceof HTMLInputElement)) throw new Error("expected an input element");
    return element;
};

describe("useAmountField", () => {
    it("marks the field as a decimal keypad", () => {
        const { getByTestId } = render(<Field />);
        expect(inputElement(getByTestId("amt")).inputMode).toBe("decimal");
    });

    it("groups the digits as they are typed", () => {
        const onValue = vi.fn();
        const { getByTestId } = render(<Field onValue={onValue} />);
        edit(inputElement(getByTestId("amt")), "1234567");
        // grouped with non-breaking spaces, never plain spaces
        expect(onValue).toHaveBeenCalledWith(`1${NB}234${NB}567`);
    });

    it("keeps a negative sign and a decimal separator", () => {
        const onValue = vi.fn();
        const { getByTestId } = render(<Field onValue={onValue} />);
        edit(inputElement(getByTestId("amt")), "-1234,5");
        expect(onValue).toHaveBeenCalledWith(`-1${NB}234,5`);
    });

    it("puts the caret back by significant characters, not raw offset", () => {
        // caret sits after "123"; once "1234567" becomes "1 234 567" the three
        // significant chars land it after "1 23", at raw index 4 — not 3, and
        // not thrown to the end
        const input = inputElement(render(<Field />).getByTestId("amt"));
        edit(input, "1234567", 3);
        expect(input.value).toBe(`1${NB}234${NB}567`);
        expect(input.selectionStart).toBe(4);
    });

    it("counts significant characters, so the caret does not drift to the end", () => {
        // caret after the first four digits of a seven-digit amount stays on its
        // own group boundary rather than snapping to the tail
        const input = inputElement(render(<Field />).getByTestId("amt"));
        edit(input, "1234567", 4);
        expect(input.value).toBe(`1${NB}234${NB}567`);
        // four significant chars: after "1 234", raw index 5
        expect(input.selectionStart).toBe(5);
    });
});

it("keeps the caret beside the sign or decimal when pasted spacing is regrouped", () => {
    const input = inputElement(render(<Field />).getByTestId("amt"));
    edit(input, "-1234,56", 1);
    expect(input.selectionStart).toBe(1);
    edit(input, "-1 2 345,67", 9);
    expect(input.value).toBe(`-12${NB}345,67`);
    expect(input.selectionStart).toBe(8);
    edit(input, "12345.67", 6);
    expect(input.value).toBe(`12${NB}345.67`);
    expect(input.selectionStart).toBe(7);
});

it("stops the caret at the last retained kopeck when pasting extra decimals", () => {
    const input = inputElement(render(<Field />).getByTestId("amt"));
    edit(input, "1000.2345");
    expect(input.value).toBe(`1${NB}000.23`);
    expect(input.selectionStart).toBe(8);
    expect(input.selectionEnd).toBe(8);
});
