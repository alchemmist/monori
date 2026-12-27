import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { StageNotice } from "./StageNotice.jsx";

it("distinguishes real edits from synthetic data without mislabeling the demo", () => {
    const host = "prestable.monori.alchemmist.xyz";
    const { rerender, container } = render(<StageNotice host={host} demo={false} />);
    expect(screen.getByLabelText("Prestable")).toHaveTextContent(
        "Edits change your real Monori data.",
    );
    rerender(<StageNotice host={host} demo />);
    expect(container).toBeEmptyDOMElement();
    rerender(<StageNotice host="dev.monori.alchemmist.xyz" demo={false} />);
    expect(screen.getByLabelText("Development")).toHaveTextContent("Use synthetic data only.");
    rerender(<StageNotice host="monori.alchemmist.xyz" demo={false} />);
    expect(container).toBeEmptyDOMElement();
});
