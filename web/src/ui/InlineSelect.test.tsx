import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, renderUI, screen, waitFor } from "../test/render.jsx";
import InlineSelect from "./InlineSelect.jsx";

describe("InlineSelect", () => {
    it("keeps a single selection when picked again without search", async () => {
        const onChange = vi.fn();
        const { user } = renderUI(
            <InlineSelect
                searchable={false}
                value="One"
                data={["One", "Two"]}
                onChange={onChange}
            />,
        );
        await user.click(screen.getByRole("button", { name: "One" }));
        expect(screen.queryByRole("textbox")).toBeNull();
        expect(screen.getAllByRole("option")).toHaveLength(2);
        await user.click(screen.getByRole("option", { name: "One" }));
        expect(onChange).toHaveBeenCalledExactlyOnceWith("One");
    });

    it.each(["AI", "ai", "Ai"])(
        "prioritizes the exact category for %s across groups",
        async (query) => {
            const onChange = vi.fn();
            const { user } = renderUI(
                <InlineSelect
                    value="Domain"
                    data={[
                        "Mail",
                        { group: "Domains", options: ["Domain"] },
                        { group: "Tools", options: ["AI tools", "AI"] },
                    ]}
                    onChange={onChange}
                />,
            );
            await user.click(screen.getByRole("button"));
            await user.type(screen.getByRole("textbox"), `${query}{Enter}`);
            expect(onChange).toHaveBeenCalledWith("AI");
        },
    );

    it("ranks flat matches and allows gaps but not reversed letters", async () => {
        const { user } = renderUI(
            <InlineSelect
                value={null}
                data={["Taxi", "Domain", "IA", "Air", "AI"]}
                onChange={vi.fn()}
            />,
        );
        await user.click(screen.getByRole("button"));
        await user.type(screen.getByRole("textbox"), "ai");
        expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
            "AI",
            "Air",
            "Domain",
            "Taxi",
        ]);
    });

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
        const trigger = screen.getByRole("button", { name: "All time" });
        for (const modifier of ["gsel_field", "gsel_s", "gsel_borderless", "gsel_full"])
            expect(trigger).not.toHaveClass(modifier);
        await user.keyboard("{Enter}");
        const single = screen.getByRole("option", { name: "All time" });
        expect(single).not.toHaveClass("gsel__multi-option");
        expect(single.querySelector("span")).toBeNull();
        expect(screen.getByRole("textbox")).toHaveFocus();
        await user.keyboard("202");
        expect(screen.getByRole("option", { name: "2024" })).toHaveAttribute(
            "data-combobox-selected",
            "true",
        );
        await user.keyboard("{ArrowDown}4{Enter}");
        expect(onChange).toHaveBeenCalledWith("2024");
        await waitFor(() => expect(screen.getByRole("button", { name: "All time" })).toHaveFocus());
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

    it("scrolls to the saved value on open and clears the search highlight when erased", async () => {
        const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
        try {
            const { user } = renderUI(
                <InlineSelect value="Rent" data={["Food", "Rent"]} onChange={vi.fn()} />,
            );
            await user.click(screen.getByRole("button", { name: "Rent" }));
            const saved = screen.getByRole("option", { name: "Rent" });
            expect(scroll.mock.contexts).toContain(saved);
            await user.keyboard("F");
            expect(screen.getByRole("option", { name: "Food" })).toHaveAttribute(
                "data-combobox-selected",
            );
            scroll.mockClear();
            await user.clear(screen.getByRole("textbox"));
            expect(document.querySelector("[data-combobox-selected]")).toBeNull();
            expect(scroll.mock.contexts).toContain(screen.getByRole("option", { name: "Rent" }));
        } finally {
            scroll.mockRestore();
        }
    });

    it("returns focus on Escape without stealing it from an outside click", async () => {
        const { user } = renderUI(
            <>
                <InlineSelect value="Rent" data={["Food", "Rent"]} onChange={vi.fn()} />
                <button>Other</button>
            </>,
        );
        const trigger = screen.getByRole("button", { name: "Rent" });
        const other = screen.getByRole("button", { name: "Other" });
        await user.click(trigger);
        await waitFor(() => expect(screen.getByRole("textbox")).toHaveFocus());
        await user.keyboard("{Escape}");
        await waitFor(() => expect(trigger).toHaveFocus());
        await user.click(trigger);
        await user.click(other);
        expect(other).toHaveFocus();
    });

    it("does not summon a touch keyboard on click but focuses search for keyboard users", async () => {
        const media = window.matchMedia.bind(window);
        const match = vi
            .spyOn(window, "matchMedia")
            .mockImplementation((query) =>
                Object.assign(media(query), { matches: query === "(pointer: coarse)" }),
            );
        try {
            const { user } = renderUI(
                <InlineSelect value="Rent" data={["Rent", "Food"]} onChange={vi.fn()} />,
            );
            const button = screen.getByRole("button", { name: "Rent" });
            await user.click(button);
            expect(screen.getByRole("textbox")).not.toHaveFocus();
            await user.click(button);
            for (const key of ["{Enter}", " "]) {
                await user.keyboard(key);
                await waitFor(() => expect(screen.getByRole("textbox")).toHaveFocus());
                await user.keyboard("{Escape}");
                await waitFor(() => expect(button).toHaveFocus());
            }
            await user.keyboard("{ArrowDown}");
            await waitFor(() => expect(screen.getByRole("textbox")).toHaveFocus());
            await user.keyboard("{Escape}");
            await waitFor(() => expect(button).toHaveFocus());
        } finally {
            match.mockRestore();
        }
    });

    it("reserves Enter for search without cancelling composition or unrelated keys", async () => {
        const key = vi.fn<(key: string) => void>();
        const { user } = renderUI(
            <div onKeyDown={(e) => key(e.key)}>
                <InlineSelect value="Rent" data={["Rent", "Food"]} onChange={vi.fn()} />
            </div>,
        );
        const button = screen.getByRole("button", { name: "Rent" });
        fireEvent.keyDown(button, { key: "Tab" });
        expect(key).toHaveBeenCalledWith("Tab");
        await user.click(button);
        const search = screen.getByRole("textbox");
        expect(document.querySelector("[data-combobox-selected]")).toBeNull();
        expect(fireEvent.keyDown(search, { key: "Enter", isComposing: true })).toBe(true);
        expect(fireEvent.keyDown(search, { key: "Enter" })).toBe(false);
        expect(key).not.toHaveBeenCalledWith("Enter");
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

it("trims a pasted query and finds nonconsecutive letters starting at the first character", async () => {
    const onChange = vi.fn();
    const { user } = renderUI(
        <InlineSelect
            value={null}
            data={[
                "Checking",
                { value: "c", label: "Cash" },
                { group: "Cards", options: [{ value: "s", label: "Savings" }] },
            ]}
            onChange={onChange}
        />,
    );
    await user.click(screen.getByRole("button"));
    await user.click(screen.getByRole("textbox"));
    await user.paste("  SvG  ");
    expect(screen.getByRole("option")).toHaveTextContent("Savings");
    await user.keyboard("{Enter}");
    expect(onChange).toHaveBeenCalledExactlyOnceWith("s");
});

it("preserves source order including a blank choice when the search is empty", async () => {
    const { user } = renderUI(
        <InlineSelect
            value={null}
            data={[{ group: "Accounts", options: ["Cash", "Card", ""] }]}
            onChange={vi.fn()}
        />,
    );
    await user.click(screen.getByRole("button"));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Cash", "Card", ""]);
});

it("fits compact rows, borderless tables and full-width form fields independently", () => {
    const css = readFileSync("src/ui/mantine/inputs.css", "utf8");
    const props = { value: "Cash", data: ["Cash"], onChange: vi.fn() };
    renderUI(
        <>
            <style>{css}</style>
            <InlineSelect {...props} label="Default" />
            <InlineSelect {...props} label="Compact" small borderless />
            <InlineSelect {...props} label="Form" field />
            <InlineSelect {...props} label="Full" fullWidth />
        </>,
    );
    const style = (name: RegExp) => getComputedStyle(screen.getByRole("button", { name }));
    expect(style(/Default/).height).toBe("28px");
    expect(style(/Default/).width).not.toBe("100%");
    expect(style(/Compact/).height).toBe("24px");
    expect(style(/Compact/).borderTopColor).toBe("rgba(0, 0, 0, 0)");
    expect(style(/Default/).borderTopColor).not.toBe(style(/Compact/).borderTopColor);
    expect(style(/Form/).width).toBe("100%");
    expect(style(/Full/).width).toBe("100%");
});

it("distinguishes income and expense sections from neutral choices", async () => {
    const css = readFileSync("src/ui/mantine/inputs.css", "utf8");
    const { user } = renderUI(
        <>
            <style>{`:root { --m-income: green; --m-expense: red; --m-text-faint: gray; } ${css}`}</style>
            <InlineSelect
                value={null}
                data={[
                    { group: "Earnings", kind: "income", options: ["Salary"] },
                    { group: "Costs", kind: "expense", options: ["Rent"] },
                    { group: "Other", options: ["Uncategorized"] },
                ]}
                onChange={vi.fn()}
            />
        </>,
    );
    await user.click(screen.getByRole("button"));
    const colors = ["Earnings", "Costs", "Other"].map(
        (label) => getComputedStyle(screen.getByText(label)).color,
    );
    expect(new Set(colors).size).toBe(3);
});

it("removes both identically named sections when the search moves to another group", async () => {
    const { user } = renderUI(
        <InlineSelect
            value={null}
            data={[
                { id: 1, group: "Home", kind: "income", options: ["Rent received"] },
                { id: 2, group: "Home", kind: "expense", options: ["Rent paid"] },
                { id: 3, group: "Travel", options: ["Taxi"] },
            ]}
            onChange={vi.fn()}
        />,
    );
    await user.click(screen.getByRole("button"));
    expect(screen.getAllByRole("option")).toHaveLength(3);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Taxi" } });
    expect(screen.getByRole("option")).toHaveTextContent("Taxi");
    expect(screen.queryByText("Home")).toBeNull();
});
