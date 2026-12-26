import {
    ArrowUpArrowDown,
    BarsAscendingAlignLeftArrowUp,
    BarsDescendingAlignLeftArrowDown,
} from "@gravity-ui/icons";
import { afterEach, expect, it, vi } from "vitest";
import { fireEvent, renderUI } from "../test/render.jsx";
import TransactionHeader from "./TransactionHeader.jsx";

const key = "monori.transactions.columnShares.v1";
const initial = [128, 234, 128, 96, 78, 144, 132, 146, 166];
const minimum = [122, 100, 96, 84, 66, 130, 96, 98, 112];
const free = 1252 - minimum.reduce((a, b) => a + b);

afterEach(() => {
    vi.restoreAllMocks();
    localStorage.removeItem(key);
});
function mount(width = 1252) {
    vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(width + 36);
    const { container, unmount } = renderUI(
        <table>
            <TransactionHeader sort={null} onSort={vi.fn()} />
        </table>,
    );
    const [selection, ...cells] = Array.from(container.querySelectorAll("th"));
    expect(selection).toBeEmptyDOMElement();
    expect(selection).toHaveStyle({ width: "36px" });
    const handles = Array.from(container.querySelectorAll<HTMLElement>(".tx-resizer"));
    const capture = vi.fn();
    for (const handle of handles) handle.setPointerCapture = capture;
    function pixels() {
        return cells.map((cell, i) =>
            cell.style.width.endsWith("%")
                ? Math.round((parseFloat(cell.style.width) * (width + 36)) / 100)
                : initial[i]!,
        );
    }
    cells.forEach((cell, i) =>
        vi
            .spyOn(cell, "getBoundingClientRect")
            .mockImplementation(() => new DOMRect(0, 0, pixels()[i], 30)),
    );
    expect(cells.map((c) => c.style.textAlign)).toEqual([
        "left",
        "left",
        "right",
        "left",
        "left",
        "left",
        "left",
        "left",
        "left",
    ]);
    expect(handles).toHaveLength(8);
    expect(handles[0]).toHaveAccessibleName("Resize Date and Description");
    expect(container.querySelectorAll(".tx-sort")).toHaveLength(2);
    return { unmount, cells, pixels, capture, handle: handles[0]!, last: handles[7]! };
}

it("previews only adjacent widths, saves the final pointer, restores proportions and resets", () => {
    const { handle, pixels, capture, unmount } = mount();
    expect(handle).toHaveAttribute("aria-valuenow", "128");
    expect(handle).toHaveAttribute("aria-valuemin", "122");
    expect(handle).toHaveAttribute("aria-valuemax", "262");
    fireEvent.pointerDown(handle, { button: 2, pointerId: 3, clientX: 100 });
    expect(capture).not.toHaveBeenCalled();
    fireEvent.pointerDown(handle, { pointerId: 1, clientX: 100 });
    fireEvent.pointerDown(handle, { pointerId: 2, clientX: 200 });
    expect(capture).toHaveBeenCalledExactlyOnceWith(1);
    fireEvent.pointerMove(handle, { pointerId: 2, clientX: 140 });
    fireEvent.pointerUp(handle, { pointerId: 2, clientX: 140 });
    expect(pixels()).toEqual(initial);
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 141 });
    expect(handle).toHaveAttribute("aria-valuenow", "169");
    expect(pixels()).toEqual([169, 193, ...initial.slice(2)]);
    expect(localStorage.getItem(key)).toBeNull();
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 155 });
    expect(pixels()).toEqual([183, 179, ...initial.slice(2)]);
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual(
        [61, 79, 32, 12, 12, 14, 36, 48, 54].map((v) => v / free),
    );
    unmount();
    const restored = mount(1252 + free);
    expect(restored.pixels()).toEqual([244, 258, 160, 108, 90, 158, 168, 194, 220]);
    for (let step = 1; step <= 5; step++) {
        fireEvent.keyDown(restored.handle, { key: "ArrowRight" });
        expect(restored.pixels()).toEqual([
            244 + 8 * step,
            258 - 8 * step,
            160,
            108,
            90,
            158,
            168,
            194,
            220,
        ]);
    }
    fireEvent.doubleClick(restored.last);
    expect(localStorage.getItem(key)).toBeNull();
    expect(restored.cells[0]!.style.width).toBe("128px");
});

it("clamps both ends, cancels capture loss and leaves clicks alone", () => {
    const { handle, pixels } = mount();
    fireEvent.pointerDown(handle, { pointerId: 1, clientX: 100 });
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 0 });
    expect(pixels().slice(0, 2)).toEqual([122, 240]);
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 300 });
    expect(pixels().slice(0, 2)).toEqual([262, 100]);
    fireEvent.lostPointerCapture(handle, { pointerId: 2 });
    expect(pixels().slice(0, 2)).toEqual([262, 100]);
    fireEvent.lostPointerCapture(handle, { pointerId: 1 });
    expect(pixels()).toEqual(initial);
    fireEvent.pointerDown(handle, { pointerId: 3, clientX: 50 });
    fireEvent.pointerUp(handle, { pointerId: 3, clientX: 50 });
    expect(localStorage.getItem(key)).toBeNull();
});

it("resizes with arrows even when storage is unavailable", () => {
    const { last, pixels } = mount();
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
        throw new Error("Unavailable");
    });
    expect(fireEvent.keyDown(last, { key: "Enter" })).toBe(true);
    expect(pixels()).toEqual(initial);
    expect(fireEvent.keyDown(last, { key: "ArrowLeft" })).toBe(false);
    expect(pixels().slice(-2)).toEqual([138, 174]);
    fireEvent.keyDown(last, { key: "ArrowRight" });
    expect(pixels()).toEqual(initial);
});

it.each([
    "{",
    "{}",
    "[1]",
    "[1,null,0,0,0,0,0,0,0]",
    "[1,0,0,0,0,0,0,0,1]",
    "[2,-1,0,0,0,0,0,0,0]",
    '[1,"0",0,0,0,0,0,0,0]',
])("ignores invalid storage %s", (data) => {
    localStorage.setItem(key, data);
    expect(mount().cells[0]!.style.width).toBe("128px");
});

it("reports the flexible description width and updates after a resize", () => {
    const { cells, handle } = mount();
    const separator = cells[2]!.querySelector(".tx-resizer")!;
    expect(separator).toHaveAttribute("aria-valuenow", "234");
    expect(separator).toHaveAttribute("aria-valuemax", "266");
    fireEvent.keyDown(handle, { key: "ArrowRight" });
    expect(separator).toHaveAttribute("aria-valuenow", "226");
    expect(handle).toHaveAttribute("aria-valuenow", "136");
});

it("uses defaults before the header has measurable space", () => {
    localStorage.setItem(key, "[1,0,0,0,0,0,0,0,0]");
    expect(mount(1252 - free).cells[0]!.style.width).toBe("128px");
});

it("allows saved zero shares and minor floating point drift", () => {
    localStorage.setItem(key, "[0,0.500001,0,0,0,0,0,0,0.5]");
    expect(mount().pixels()).toEqual([122, 274, 96, 84, 66, 130, 96, 98, 286]);
});

it("subscribes to geometry changes and releases its observer", () => {
    const observe = vi.spyOn(ResizeObserver.prototype, "observe");
    const disconnect = vi.spyOn(ResizeObserver.prototype, "disconnect");
    const { cells, unmount } = mount();
    expect(observe).toHaveBeenCalledWith(cells[0]!.parentElement);
    unmount();
    expect(disconnect).toHaveBeenCalled();
});

it("ignores pointer events outside a drag", () => {
    const { handle, pixels } = mount();
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 200 });
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 200 });
    fireEvent.lostPointerCapture(handle, { pointerId: 1 });
    expect(pixels()).toEqual(initial);
    expect(localStorage.getItem(key)).toBeNull();
});

it("shows distinct directional icons on the active column only", () => {
    const view = (direction?: "ascending" | "descending") => (
        <table>
            <TransactionHeader
                sort={direction ? { column: "Date", direction } : null}
                onSort={vi.fn()}
            />
        </table>
    );
    const { container, rerender } = renderUI(view());
    const date = container.querySelector(".tx-sort_date")!;
    const amount = container.querySelector(".tx-sort_amount")!;
    const icons = renderUI(
        <>
            <ArrowUpArrowDown />
            <BarsAscendingAlignLeftArrowUp />
            <BarsDescendingAlignLeftArrowDown />
        </>,
    ).container.querySelectorAll("svg");
    const icon = (button: Element) => button.querySelector("svg")!.innerHTML;
    expect(icon(date)).toBe(icons[0]!.innerHTML);
    rerender(view("ascending"));
    expect(icon(date)).toBe(icons[1]!.innerHTML);
    rerender(view("descending"));
    expect(icon(date)).toBe(icons[2]!.innerHTML);
    expect(icon(amount)).toBe(icons[0]!.innerHTML);
});
