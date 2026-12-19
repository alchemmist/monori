import { expect, it, vi } from "vitest";
import { renderUI } from "../test/render.jsx";
import AllocationBar from "./AllocationBar.jsx";

it("draws contiguous proportional segments and cycles the palette", () => {
    const { container } = renderUI(
        <AllocationBar
            amounts={[10, 30, 40]}
            total={80}
            colors={["var(--accent)", "var(--muted)"]}
            onChange={vi.fn()}
        />,
    );
    expect(container.querySelector<HTMLElement>(".split-allocation")?.style.background).toBe(
        "linear-gradient(90deg, var(--accent) 0% 12.5%, var(--muted) 12.5% 50%, var(--accent) 50% 100%)",
    );
});
