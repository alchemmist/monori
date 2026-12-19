import { useState } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useLedgerSelection } from "./useLedgerSelection.js";
const keys = [1, null, "pair"];
function Ledger({ rows = keys }: { rows?: typeof keys }) {
    const [selected, setSelected] = useState(new Set<string | number>());
    const { handlers, onCheckboxChange } = useLedgerSelection(rows, selected, setSelected, 30);
    return (
        <>
            <table>
                <tbody {...handlers}>
                    <tr>
                        <td className="tx-selection">
                            <input
                                type="checkbox"
                                data-selection-index="0"
                                checked={selected.has(1)}
                                onChange={(event) => onCheckboxChange(1, event.nativeEvent)}
                            />
                        </td>
                    </tr>
                </tbody>
            </table>
            <output>{[...selected].join(",")}</output>
        </>
    );
}
const scrollMock = vi.fn();
afterEach(() => {
    scrollMock.mockClear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
});
it("extends and reverses a range across gaps and consumes only its own click", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("scrollBy", scrollMock);
    render(<Ledger />);
    const box = screen.getByRole("checkbox");
    const output = screen.getByRole("status");
    fireEvent.pointerDown(box, { pointerId: 1, button: 0 });
    fireEvent.pointerMove(box, { pointerId: 1, clientY: window.innerHeight });
    expect(output.textContent).toBe("1,pair");
    await act(async () => {
        await vi.advanceTimersByTimeAsync(40);
    });
    expect(scrollMock).toHaveBeenCalledWith(0, 10);
    expect(output).toHaveTextContent("1,pair");
    fireEvent.pointerMove(box, { pointerId: 1, clientY: 5 });
    expect(output.textContent).toBe("1");
    fireEvent.pointerUp(box);
    fireEvent.click(box, { detail: 1 });
    expect(output.textContent).toBe("1");
    fireEvent.click(box, { detail: 1 });
    expect(output.textContent).toBe("");
    fireEvent.click(box);
    fireEvent.pointerDown(box, { pointerId: 1, button: 0 });
    fireEvent.pointerMove(box, { pointerId: 1, clientY: 70 });
    expect(output.textContent).toBe("");
});

it("stops a captured drag before a replacement row order can extend it", () => {
    const { rerender } = render(<Ledger />);
    const box = screen.getByRole("checkbox");
    fireEvent.pointerDown(box, { button: 0, pointerId: 1 });
    rerender(<Ledger rows={[1, 2, 3]} />);
    fireEvent.pointerMove(box, { pointerId: 1, clientY: 75 });
    expect(screen.getByRole("status").textContent).toBe("1");
});
