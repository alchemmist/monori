import { expect, it, vi } from "vitest";
import { fireEvent, renderUI, screen } from "../test/render.jsx";
import TransactionDateFilter from "./TransactionDateFilter.jsx";

vi.mock("./TransactionCalendar.jsx", () => {
    throw new Error("Calendar chunk unavailable");
});

it("keeps typed dates usable after a failed calendar download and offers reload", async () => {
    const onChange = vi.fn();
    const { user } = renderUI(
        <TransactionDateFilter value={null} onChange={onChange} latestDate="2026-03-01" />,
    );
    await user.click(screen.getByRole("button", { name: "Date range" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Calendar could not load");
    const from = screen.getByLabelText("From date");
    expect(from).not.toHaveFocus();
    expect(from).toHaveAttribute("placeholder", "dd.mm.yyyy");
    await user.type(from, "01032026");
    expect(from).toHaveValue("01.03.2026");
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2026-03-20" } });
    await user.click(screen.getByRole("button", { name: "Apply dates" }));
    expect(onChange).toHaveBeenCalledWith(["2026-03-01", "2026-03-20"]);
    await user.click(screen.getByRole("button", { name: "Date range" }));
    const reload = vi.fn();
    vi.stubGlobal("location", { reload });
    try {
        await user.click(screen.getByRole("button", { name: "Reload page" }));
        expect(reload).toHaveBeenCalledOnce();
    } finally {
        vi.unstubAllGlobals();
    }
});
