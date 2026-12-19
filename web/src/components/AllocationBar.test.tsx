import { expect, it, vi } from "vitest";
import { renderUI } from "../test/render.jsx";
import AllocationBar from "./AllocationBar.jsx";

it("draws contiguous proportional segments and cycles the palette", () => {
    const { container } = renderUI(
        <AllocationBar
            amounts={[10, 30, 40]}
            total={80}
            colors={["red", "blue"]}
            onChange={vi.fn()}
        />,
    );
    expect(container.querySelector<HTMLElement>(".split-allocation")?.style.background).toBe(
        "linear-gradient(90deg, red 0%, red 12.5%, blue 12.5%, blue 50%, red 50%, red 100%)",
    );
});
