import { expect, it, vi } from "vitest";
import { renderUI, screen } from "../test/render.jsx";
import { TransactionDateCell } from "./TransactionDateFilter.jsx";

vi.mock("./TransactionCalendar.jsx", () => ({
    default: ({ onChange }: { onChange: (day: null) => void }) => (
        <button onClick={() => onChange(null)}>Clear selection</button>
    ),
}));

it("does not clear a required transaction date on an empty calendar selection", async () => {
    const onChange = vi.fn();
    const { user } = renderUI(<TransactionDateCell value="2025-03-10" onChange={onChange} />);
    await user.click(screen.getByRole("button", { name: "Choose date" }));
    await user.click(await screen.findByRole("button", { name: "Clear selection" }));
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByText("10.03.2025")).toBeInTheDocument();
});
