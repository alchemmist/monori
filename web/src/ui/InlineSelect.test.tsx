import { describe, expect, it, vi } from "vitest";
import { renderUI, screen } from "../test/render.jsx";
import InlineSelect from "./InlineSelect.jsx";

describe("InlineSelect", () => {
    it("focuses search and submits the first matching year without submitting the parent", async () => {
        const onChange = vi.fn();
        const onEnter = vi.fn();
        const { user } = renderUI(
            <div
                onKeyDown={(e) => {
                    if (e.key === "Enter") onEnter();
                }}
            >
                <InlineSelect
                    value="All time"
                    data={["All time", "2024", "2025"]}
                    onChange={onChange}
                />
            </div>,
        );
        screen.getByRole("button", { name: "All time" }).focus();
        await user.keyboard("{Enter}");
        expect(screen.getByRole("textbox")).toHaveFocus();
        await user.keyboard("202");
        expect(screen.getByRole("option", { name: "2024" })).toHaveAttribute(
            "data-combobox-selected",
            "true",
        );
        await user.keyboard("{ArrowDown}4{Enter}");
        expect(onChange).toHaveBeenCalledWith("2024");
        expect(onEnter).not.toHaveBeenCalled();
    });

    it("accepts keyboard navigation in a grouped search and ignores an empty result", async () => {
        const onChange = vi.fn();
        const { user } = renderUI(
            <InlineSelect
                value="Rent"
                data={[{ group: "Home", options: ["Rent", "Electricity"] }]}
                onChange={onChange}
            />,
        );
        await user.click(screen.getByRole("button", { name: "Rent" }));
        await user.keyboard("xyz{Enter}");
        expect(onChange).not.toHaveBeenCalled();
        await user.clear(screen.getByRole("textbox"));
        await user.keyboard("home{ArrowDown}{Enter}");
        expect(onChange).toHaveBeenCalledWith("Electricity");
    });

    it("filters grouped options by group name or option label and submits the chosen value", async () => {
        const onChange = vi.fn();
        const { user } = renderUI(
            <InlineSelect
                searchable
                value="rent"
                onChange={onChange}
                data={[
                    { value: "none", label: "Uncategorized" },
                    {
                        group: "Home",
                        kind: "expense",
                        options: [
                            { value: "rent", label: "Rent" },
                            { value: "power", label: "Electricity" },
                        ],
                    },
                    {
                        group: "Income",
                        kind: "income",
                        options: [{ value: "pay", label: "Salary" }],
                    },
                ]}
            />,
        );

        await user.click(screen.getByRole("button", { name: "Rent" }));
        expect(screen.getByRole("option", { name: "Rent" })).toHaveAttribute(
            "data-selected",
            "true",
        );
        expect(screen.getByRole("option", { name: "Electricity" })).not.toHaveAttribute(
            "data-selected",
        );
        const search = screen.getByRole("textbox");
        await user.type(search, "home");
        expect(screen.getByRole("option", { name: "Rent" })).toBeInTheDocument();
        expect(screen.getByRole("option", { name: "Electricity" })).toBeInTheDocument();
        expect(screen.queryByRole("option", { name: "Salary" })).not.toBeInTheDocument();

        await user.clear(search);
        await user.type(search, "elec");
        await user.click(screen.getByRole("option", { name: "Electricity" }));
        expect(onChange).toHaveBeenCalledWith("power");
    });

    it("shows an empty result for a search that matches neither group nor option", async () => {
        const { user } = renderUI(
            <InlineSelect
                searchable
                value={null}
                onChange={() => {}}
                data={["January", "February"]}
            />,
        );
        await user.click(screen.getByRole("button", { name: "—" }));
        await user.type(screen.getByRole("textbox"), "zzz");
        expect(screen.getByText("Nothing found")).toBeInTheDocument();
    });

    it("keeps loose options searchable and resets a search when the menu closes", async () => {
        const { user } = renderUI(
            <InlineSelect
                searchable
                value="rent"
                onChange={() => {}}
                data={[
                    { value: "none", label: "Uncategorized" },
                    { group: "Home", options: [{ value: "rent", label: "Rent" }] },
                ]}
            />,
        );

        await user.click(screen.getByRole("button", { name: "Rent" }));
        const search = screen.getByRole("textbox");
        await user.type(search, "uncat");
        expect(screen.getByRole("option", { name: "Uncategorized" })).toBeInTheDocument();
        expect(screen.queryByRole("option", { name: "Rent" })).not.toBeInTheDocument();

        await user.click(screen.getByRole("button", { name: "Rent" }));
        await user.click(screen.getByRole("button", { name: "Rent" }));
        expect(screen.getByRole("textbox")).toHaveValue("");
        expect(screen.getByRole("option", { name: "Rent" })).toBeInTheDocument();
    });

    it("uses a supplied label and placeholder when the current value is absent", async () => {
        const { user } = renderUI(
            <InlineSelect
                field
                label="Account"
                placeholder="Choose account"
                value="removed"
                onChange={() => {}}
                data={[{ value: "cash", label: "Cash" }]}
            />,
        );

        await user.click(screen.getByRole("button", { name: /accountchoose account/i }));
        expect(screen.getByRole("option", { name: "Cash" })).toBeInTheDocument();
    });
});
