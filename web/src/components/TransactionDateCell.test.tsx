import { expect, it, vi } from "vitest";
import { renderUI, screen } from "../test/render.jsx";
import { TransactionDateCell } from "./TransactionDateFilter.jsx";

async function edit() {
    const onChange = vi.fn();
    const { user } = renderUI(<TransactionDateCell value="2025-03-10" onChange={onChange} />);
    await user.click(screen.getByRole("button", { name: "Date" }));
    return { user, onChange };
}

it.each(["12.01.2026", "12.1.2026", "12012026", "12/1/2026"])("accepts %s", async (text) => {
    const { user, onChange } = await edit();
    await user.keyboard(text + "{Enter}");
    expect(onChange).toHaveBeenCalledWith("2026-01-12");
});

it("inserts dots while typing and permits corrections before blur", async () => {
    const { user, onChange } = await edit();
    await user.keyboard("01022026");
    expect(screen.getByRole("textbox")).toHaveValue("01.02.2026");
    await user.keyboard("{Backspace}7");
    await user.tab();
    expect(onChange).toHaveBeenCalledWith("2027-02-01");
});

it.each([
    "32.13.2026",
    "00.01.2026",
    "01.00.2026",
    "31.04.2026",
    "31.02.2026",
    "29.2.2025",
    "1.1.20",
    "10.3.2025",
])("does not update for %s", async (text) => {
    const { user, onChange } = await edit();
    await user.keyboard(text + "{Enter}");
    expect(onChange).not.toHaveBeenCalled();
});

it("shows the remaining mask without inserting placeholders into the value", async () => {
    const { user } = await edit();
    await user.keyboard("{Backspace}");
    expect(document.querySelector(".tx-edit__hint")?.textContent).toBe(
        "\u2007\u2007.\u2007\u2007.",
    );
    await user.keyboard("12");
    expect(document.querySelector(".tx-edit__hint")?.textContent).toBe("12.\u2007\u2007.");
    expect(screen.getByRole("textbox")).toHaveValue("12");
    await user.keyboard(".1.20");
    expect(document.querySelector(".tx-edit__hint")).toBeNull();
});

it("selects a single day in the original month and closes the picker", async () => {
    const onChange = vi.fn();
    const { user } = renderUI(<TransactionDateCell value="2025-03-10" onChange={onChange} />);
    const trigger = screen.getByRole("button", { name: "Choose date" });
    await user.click(trigger);
    expect(await screen.findByRole("button", { name: "Choose month" })).toHaveTextContent(
        "March 2025",
    );
    await user.click(screen.getByRole("button", { name: "20 March 2025" }));
    expect(onChange).toHaveBeenCalledWith("2025-03-20");
    expect(screen.queryByRole("button", { name: "Choose month" })).toBeNull();
    await user.click(trigger);
    await user.click(await screen.findByRole("button", { name: "10 March 2025" }));
    expect(onChange).toHaveBeenCalledTimes(1);
});

it("accepts a pasted ISO date", async () => {
    const { user, onChange } = await edit();
    await user.paste("2024-02-29");
    expect(screen.getByRole("textbox")).toHaveValue("29.02.2024");
    await user.keyboard("{Enter}");
    expect(onChange).toHaveBeenCalledWith("2024-02-29");
});

it.each(["x2024-02-29", "2024-02-29x", "x29.02.2024", "29.02.2024x"])(
    "rejects partial matches in %s",
    async (text) => {
        const { user, onChange } = await edit();
        await user.paste(text);
        expect(screen.getByRole<HTMLInputElement>("textbox").value).toMatch(
            text.startsWith("x") ? /^x/ : /x$/,
        );
        await user.keyboard("{Enter}");
        expect(onChange).not.toHaveBeenCalled();
    },
);

it("trims a pasted date and leaves the middle segment editable", async () => {
    const { user, onChange } = await edit();
    await user.paste(" 2024-02-29 ");
    const input = screen.getByRole<HTMLInputElement>("textbox");
    expect(input).toHaveValue("29.02.2024");
    input.setSelectionRange(2, 3);
    await user.keyboard("-");
    expect(input).toHaveValue("29-02.2024");
    await user.keyboard("{Enter}");
    expect(onChange).toHaveBeenCalledWith("2024-02-29");
});
