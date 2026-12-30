import { act, fireEvent } from "@testing-library/react";
import { Link, MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { renderUI, resetStore, seed, tx, screen, waitFor } from "../../test/render.jsx";
import { api } from "../../api.js";
import { useStore } from "../../store.js";
import Tree from "./Tree.jsx";
import RulesPage from "./RulesPage.jsx";
import * as engine from "./model.js";

const rule = engine.newRule(2, "Food");
const document: engine.Document = { version: 1, revision: 0, rules: [rule] };
const result: engine.Preview = {
    token: "preview",
    rows: [1, 2, 3, 4].map((id) => ({
        id,
        category: id <= 2 ? 2 : null,
        pending: id <= 2,
        comment: "Takeaway",
        hits: id <= 2 ? [rule.id] : [],
    })),
};
const summary = {
    total: 4,
    covered: 2,
    pending: 2,
    conflicts: 0,
    conflicting: [],
    counts: { [rule.id]: 2 },
    suggestions: 1,
};
function mount() {
    const snapshot = seed({
        transactions: [
            tx(1, { description: "Food A" }),
            tx(2, { description: "Food B" }),
            tx(3, { description: "Cafe", categoryId: 2, date: "2026-02-01" }),
            tx(4, { description: "Cafe" }),
        ],
    });
    return renderUI(
        <MemoryRouter>
            <RulesPage snapshot={snapshot} />
        </MemoryRouter>,
    );
}
beforeEach(() => {
    vi.restoreAllMocks();
    resetStore();
    vi.spyOn(engine, "read").mockResolvedValue(document);
    vi.spyOn(engine, "stats").mockResolvedValue(summary);
    vi.spyOn(engine, "preview").mockResolvedValue(result);
    vi.spyOn(engine, "activity").mockResolvedValue([]);
});
it("uses the shared loader without visible text until rules are ready", async () => {
    mount();
    const loader = screen.getByRole("status", { name: "Loading" });
    expect(loader).toHaveClass("page-loader");
    expect(loader.querySelector(".mint__coin")).toBeInTheDocument();
    expect(loader.textContent).toBe("");
    expect(engine.read).toHaveBeenCalled();
    await screen.findByText("Run rules");
    expect(loader).not.toBeInTheDocument();
});
it("does not save or apply a dry run and sends only checked IDs", async () => {
    const apply = vi.spyOn(engine, "apply").mockResolvedValue({ updated: 1 });
    vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    const { user } = mount();
    await user.click(await screen.findByText("Run rules"));
    await user.click(await screen.findByLabelText("Apply to transaction 1"));
    expect(apply).not.toHaveBeenCalled();
    await user.click(screen.getByText("Apply 1 change"));
    expect(apply).toHaveBeenCalledWith("preview", [2]);
});
it("recomputes uncovered IDs on click, not from stale summary data", async () => {
    const link = vi.spyOn(api, "createTransactionLink").mockResolvedValue({ link: "selection" });
    const { user } = mount();
    await user.click(await screen.findByText("Coverage"));
    expect(screen.getByText("2 uncovered transactions")).toBeVisible();
    vi.mocked(engine.preview).mockResolvedValue({ ...result, rows: result.rows.slice(0, 3) });
    await user.click(screen.getByText("Show uncovered transactions"));
    await waitFor(() => expect(link).toHaveBeenCalledWith([3]));
});
it("reviews a recurring gap in the builder before saving", async () => {
    const save = vi.spyOn(engine, "save").mockResolvedValue(document);
    const { user } = mount();
    await user.click(await screen.findByText("Suggestions"));
    await user.click(screen.getByText("Review rule"));
    expect(screen.getByPlaceholderText("Rule name")).toHaveValue("Cafe");
    expect(save).not.toHaveBeenCalled();
    await user.click(screen.getByText("Condition"));
    await user.click(screen.getByText("Group"));
    expect(screen.getAllByPlaceholderText("Value")).toHaveLength(3);
    await user.click(screen.getByRole("button", { name: "Remove group" }));
    expect(screen.getAllByPlaceholderText("Value")).toHaveLength(2);
    expect(screen.getByText("Save rule")).toBeDisabled();
    await user.click(screen.getAllByRole("button", { name: "Remove condition" })[1]!);
    expect(screen.getAllByPlaceholderText("Value")).toHaveLength(1);
});
it("keeps exact minor units through nested amounts and rejects incomplete ranges", () => {
    const range: engine.Group = {
        mode: "any",
        nodes: [{ field: "amount", op: "between", value: "0.01", end: "19.99" }],
    };
    const nested: engine.Group = { mode: "all", nodes: [range] };
    const stored = engine.amounts(nested, true);
    expect(engine.summary(stored)).toContain("0.01 – 19.99 (account currency)");
    expect(engine.amounts(stored, false)).toEqual(nested);
    expect(engine.complete({ mode: "all", nodes: [engine.blank()] })).toBe(false);
});
const click = (text: string) => fireEvent.click(screen.getByText(text));
const change = (placeholder: string, value: string) =>
    fireEvent.change(screen.getByPlaceholderText(placeholder), { target: { value } });
it("edits, previews and saves the same rule id", async () => {
    const save = vi.spyOn(engine, "save").mockResolvedValue(document);
    const { container, user } = mount();
    await user.click(await screen.findByText("Food"));
    change("Rule name", "Updated");
    change("Optional comment", "Lunch");
    change("Value", "Soup");
    await user.click(container.querySelector(".split section > .gsel")!);
    await user.click(screen.getByRole("option", { name: "Rent" }));
    await screen.findByText(/2 matches/);
    click("Save rule");
    expect(save).toHaveBeenCalledWith(
        expect.objectContaining({
            rules: [
                expect.objectContaining({
                    id: rule.id,
                    comment: "Lunch",
                    category: 3,
                    name: "Updated",
                }),
            ],
        }),
    );
    await waitFor(() => expect(screen.queryByPlaceholderText("Rule name")).toBeNull());
});
it("keeps a collapsed draft separate from list writes and saves it against the latest revision", async () => {
    const other = engine.newRule(3, "Rent bill");
    vi.mocked(engine.read).mockResolvedValue({ ...document, rules: [rule, other] });
    const save = vi.spyOn(engine, "save").mockImplementation(async (doc) => ({
        ...doc,
        revision: doc.revision + 1,
    }));
    mount();
    fireEvent.click(await screen.findByText("Food"));
    change("Rule name", "Lunch");
    fireEvent.click(screen.getByLabelText("Collapse Edit rule"));
    fireEvent.click(screen.getByLabelText("Rent bill"));
    const paused = { ...other, enabled: false };
    expect(save).toHaveBeenCalledExactlyOnceWith({ ...document, rules: [rule, paused] });
    await waitFor(() => expect(screen.getByLabelText("Rent bill")).toBeEnabled());
    fireEvent.click(screen.getByLabelText("Expand Edit rule"));
    expect(screen.getByPlaceholderText("Rule name")).toHaveValue("Lunch");
    await waitFor(() => expect(screen.getByText("Save rule")).toBeEnabled());
    click("Save rule");
    expect(save).toHaveBeenLastCalledWith({
        ...document,
        revision: 1,
        rules: [{ ...rule, name: "Lunch" }, paused],
    });
    await screen.findByText("Lunch");
    expect(screen.queryByPlaceholderText("Rule name")).toBeNull();
});
it("keeps list status changes when saving edits to the same rule", async () => {
    const save = vi.spyOn(engine, "save").mockImplementation(async (doc) => doc);
    mount();
    fireEvent.click(await screen.findByText("Food"));
    change("Rule name", "Lunch");
    fireEvent.click(screen.getByLabelText("Food"));
    await screen.findByText(/will be saved paused/);
    await waitFor(() => expect(screen.getByText("Save rule")).toBeEnabled());
    click("Save rule");
    expect(save).toHaveBeenLastCalledWith({
        ...document,
        rules: [{ ...rule, enabled: false, name: "Lunch" }],
    });
    await screen.findByText("Lunch");
});
it("does not close newer edits when a save finishes", async () => {
    let finish!: (doc: engine.Document) => void;
    vi.spyOn(engine, "save").mockReturnValue(
        new Promise((resolve) => {
            finish = resolve;
        }),
    );
    mount();
    fireEvent.click(await screen.findByText("Food"));
    change("Rule name", "Lunch");
    await waitFor(() => expect(screen.getByText("Save rule")).toBeEnabled());
    click("Save rule");
    change("Rule name", "Dinner");
    finish({ ...document, revision: 1, rules: [{ ...rule, name: "Lunch" }] });
    await screen.findByText("Lunch");
    expect(screen.getByPlaceholderText("Rule name")).toHaveValue("Dinner");
});
it("consumes subsequent transaction selections once and protects unsaved edits", async () => {
    const snapshot = seed({ transactions: [tx(1), tx(2)] });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    renderUI(
        <MemoryRouter initialEntries={[{ pathname: "/rules", state: { ruleIds: [1] } }]}>
            <Link to="/rules" state={{ ruleIds: [2] }}>
                Create from selection
            </Link>
            <RulesPage snapshot={snapshot} />
        </MemoryRouter>,
    );
    expect(await screen.findByPlaceholderText("Rule name")).toHaveValue("tx 1");
    change("Rule name", "My draft");
    fireEvent.click(screen.getByLabelText("Collapse New rule"));
    click("Create from selection");
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
    expect(screen.getByPlaceholderText("Rule name")).toHaveValue("My draft");
    click("Create from selection");
    await waitFor(() => expect(screen.getByPlaceholderText("Rule name")).toHaveValue("tx 2"));
    expect(screen.getByPlaceholderText("Value")).toHaveValue("tx 2");
    expect(screen.getByLabelText("Expand New rule")).toHaveAttribute("aria-hidden", "true");
    fireEvent.click(screen.getByLabelText("Close New rule"));
    expect(screen.queryByPlaceholderText("Rule name")).toBeNull();
});
it("refreshes the draft preview after applying a run without another edit", async () => {
    vi.spyOn(engine, "apply").mockResolvedValue({ updated: 2 });
    mount();
    fireEvent.click(await screen.findByText("Food"));
    change("Rule name", "Lunch");
    await screen.findByText(/2 matches/);
    click("Run rules");
    const apply = await screen.findByText("Apply 2 changes");
    vi.mocked(engine.preview).mockResolvedValue({ ...result, rows: [] });
    fireEvent.click(apply);
    await screen.findByText(/0 matches/);
    expect(screen.getByText("Save rule")).toBeEnabled();
    expect(engine.preview).toHaveBeenLastCalledWith({
        ...document,
        rules: [{ ...rule, name: "Lunch" }],
    });
});
it("filters and pauses without rewriting history", async () => {
    const save = vi.spyOn(engine, "save").mockResolvedValue(document);
    const { container } = mount();
    await screen.findByText("Food");
    fireEvent.click(screen.getByText("Active rules"));
    change("Search rules…", "unknown");
    expect(screen.queryByText("Food")).toBeNull();
    fireEvent.click(container.querySelector(".metrics button:last-child")!);
    expect(screen.queryByText("Food")).toBeNull();
    fireEvent.click(container.querySelector(".conflict-filter")!);
    fireEvent.click(screen.getByLabelText("Food"));
    expect(save).toHaveBeenCalledWith(
        expect.objectContaining({ rules: [expect.objectContaining({ enabled: false })] }),
    );
    await waitFor(() => expect(screen.getByLabelText("Food")).toBeEnabled());
});
it("refreshes history on undo without waiting for the snapshot to change", async () => {
    const undo = vi.spyOn(engine, "undo").mockResolvedValue({ updated: 1 });
    const load = vi.spyOn(useStore.getState(), "load");
    vi.mocked(engine.activity).mockResolvedValueOnce([
        { id: 4, at: "2026-03-04", kind: "rules.applied", count: 1 },
    ]);
    mount();
    fireEvent.click(await screen.findByText("Activity"));
    fireEvent.click(await screen.findByText("Undo run"));
    expect(await screen.findByText("No rule activity yet.")).toBeVisible();
    expect(load).not.toHaveBeenCalled();
    expect(undo).toHaveBeenCalledWith(4);
});
it("reports read and activity failures", async () => {
    vi.mocked(engine.read).mockRejectedValueOnce(new Error("Read failed"));
    const view = mount();
    expect(await screen.findByText("Read failed")).toBeVisible();
    view.unmount();
    vi.mocked(engine.activity).mockRejectedValueOnce(new Error("History failed"));
    mount();
    fireEvent.click(await screen.findByText("Activity"));
    expect(await screen.findByText("History failed")).toBeVisible();
});
it("converts legacy categories without a ledger reload", async () => {
    const convert = vi.spyOn(engine, "convert").mockResolvedValue(document);
    const load = vi.spyOn(useStore.getState(), "load");
    mount();
    fireEvent.click(await screen.findByText("Convert keywords to rules"));
    await waitFor(() => expect(screen.queryByText("Convert keywords to rules")).toBeNull());
    expect(load).not.toHaveBeenCalled();
    expect(convert).toHaveBeenCalledWith(0, [[2, ["food"]]]);
});
it("closes both docked panels and keeps the list mounted after apply", async () => {
    vi.spyOn(engine, "apply").mockResolvedValue({ updated: 2 });
    const load = vi.spyOn(useStore.getState(), "load");
    mount();
    fireEvent.click(await screen.findByText("New rule"));
    fireEvent.click(screen.getByLabelText("Close New rule"));
    click("Run rules");
    fireEvent.click(await screen.findByLabelText("Close Run rules"));
    click("Run rules");
    fireEvent.click(await screen.findByText("Apply 2 changes"));
    expect(await screen.findByText("Updated 2 transactions")).toBeVisible();
    expect(load).not.toHaveBeenCalled();
    expect(screen.getByText("Food")).toBeVisible();
    expect(engine.stats).toHaveBeenCalledTimes(2);
});
it("opens a multi-row selection across months", async () => {
    const link = vi.spyOn(api, "createTransactionLink").mockResolvedValue({ link: "many" });
    const { container } = mount();
    await screen.findByText("Food");
    fireEvent.click(container.querySelectorAll(".metrics button")[1]!);
    fireEvent.click(await screen.findByText("Show uncovered transactions"));
    await waitFor(() => expect(link).toHaveBeenCalledWith([3, 4]));
});
it("reorders via drag and rolls back a stale write, cancelling interrupted gestures", async () => {
    const second = engine.newRule(3, "Rent bill");
    vi.mocked(engine.read).mockResolvedValue({ ...document, rules: [rule, second] });
    const save = vi.spyOn(engine, "save").mockRejectedValue(new Error("Revision changed"));
    const { container } = mount();
    await screen.findByText("Food");
    const handle = container.querySelector<HTMLElement>(".handle")!;
    handle.setPointerCapture = vi.fn();
    const animate = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "animate", { value: animate, configurable: true });
    const scroll = vi.spyOn(window, "scrollBy").mockImplementation(() => {});
    const start = () =>
        fireEvent.pointerDown(handle, { isPrimary: true, button: 0, clientY: 100, pointerId: 1 });
    const drag = () => {
        start();
        fireEvent.pointerMove(handle, { clientY: 102 });
        fireEvent.pointerMove(handle, { clientY: 200 });
    };
    for (const event of ["pointercancel", "lostpointercapture", "blur", "resize", "keydown"]) {
        drag();
        expect(container.querySelector(".slot")).not.toBeNull();
        if (event === "keydown") fireEvent.keyDown(window, { key: "Escape" });
        else fireEvent(event === "blur" || event === "resize" ? window : handle, new Event(event));
        expect(container.querySelector(".carried")).toBeNull();
        expect(save).not.toHaveBeenCalled();
    }
    drag();
    fireEvent.pointerMove(handle, { clientY: innerHeight + 20 });
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    fireEvent.pointerMove(handle, { clientY: 0 });
    await waitFor(() => expect(scroll).toHaveBeenCalledWith(0, -16));
    fireEvent.pointerMove(handle, { clientY: 200 });
    const ghost = container.querySelector<HTMLElement>(".carried")!;
    vi.spyOn(ghost, "getBoundingClientRect").mockReturnValue(new DOMRect(10, 30, 150, 30));
    fireEvent.pointerUp(handle);
    expect(await screen.findByText("Revision changed")).toBeVisible();
    expect(save).toHaveBeenCalledExactlyOnceWith({ ...document, rules: [second, rule] });
    expect(animate).toHaveBeenCalled();
    expect(container.querySelector(".item .name")).toHaveTextContent("Food");
    Reflect.deleteProperty(HTMLElement.prototype, "animate");
    scroll.mockRestore();
});
it("duplicates, promotes and deletes via the row actions", async () => {
    const second = engine.newRule(3, "Rent bill");
    vi.mocked(engine.read).mockResolvedValue({ ...document, rules: [rule, second] });
    const save = vi.spyOn(engine, "save").mockImplementation(async (doc) => doc);
    const { user } = mount();
    await screen.findByText("Food");
    const menu = async (index: number, name: string) => {
        await user.click(screen.getAllByLabelText("Actions")[index]!);
        await user.click(await screen.findByText(name));
    };
    await menu(0, "Move to top");
    expect(save).not.toHaveBeenCalled();
    await menu(1, "Duplicate");
    expect(screen.getByPlaceholderText("Rule name")).toHaveValue("Rent bill copy");
    fireEvent.click(screen.getByLabelText("Close New rule"));
    await menu(1, "Move to top");
    expect(save).toHaveBeenCalledWith({ ...document, rules: [second, rule] });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await menu(0, "Delete");
    expect(save).toHaveBeenLastCalledWith(document);
});
it("distinguishes empty account, empty document and no search results", async () => {
    vi.mocked(engine.read)
        .mockResolvedValueOnce({ ...document, rules: [] })
        .mockResolvedValueOnce({ ...document, rules: [] });
    for (const categories of [[], [{ id: 2, groupId: 2, name: "Bakery", keywords: "" }]]) {
        const view = renderUI(
            <MemoryRouter>
                <RulesPage snapshot={seed({ categories })} />
            </MemoryRouter>,
        );
        expect(
            await screen.findByText(categories.length ? /Create your first/ : /Create a category/),
        ).toBeVisible();
        view.unmount();
    }
    const view = renderUI(
        <MemoryRouter>
            <RulesPage snapshot={seed({ categories: [] })} />
        </MemoryRouter>,
    );
    await screen.findByText("Food");
    change("Search rules…", "nothing");
    expect(screen.getByText("No matching rules.")).toBeVisible();
    view.unmount();
});
it("keeps unsaved draft disabled if the preview fails", async () => {
    vi.mocked(engine.preview).mockRejectedValue(new Error("offline"));
    mount();
    fireEvent.click(await screen.findByText("Food"));
    expect(await screen.findByRole("alert")).toHaveTextContent("offline");
    expect(screen.getByText("Save rule")).toBeDisabled();
    vi.mocked(engine.preview).mockResolvedValue(result);
    click("Retry preview");
    await screen.findByText(/2 matches/);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("Save rule")).toBeEnabled();
});
it("previews and saves the same paused duplicate with a name inside the server limit", async () => {
    const paused = { ...rule, name: "A".repeat(100), enabled: false };
    vi.mocked(engine.read).mockResolvedValue({ ...document, rules: [paused] });
    const save = vi.spyOn(engine, "save").mockImplementation(async (doc) => doc);
    const { user } = mount();
    await user.click(await screen.findByLabelText("Actions"));
    await user.click(await screen.findByText("Duplicate"));
    const name = "A".repeat(95) + " copy";
    expect(screen.getByPlaceholderText("Rule name")).toHaveValue(name);
    expect(screen.getByText(/will be saved paused/)).toBeVisible();
    await waitFor(() => expect(screen.getByText("Save rule")).toBeEnabled());
    const preview = vi.mocked(engine.preview).mock.calls[0]![0];
    expect(preview.rules[1]).toMatchObject({ name, enabled: false });
    click("Save rule");
    expect(save).toHaveBeenCalledExactlyOnceWith(preview);
    await screen.findByText(name);
});
it("handles past activity and reselecting a history row", async () => {
    vi.mocked(engine.activity).mockResolvedValue([
        { id: 1, kind: "rules.saved", count: 1, at: "2026-01-01" },
        { id: 2, kind: "rules.undone", count: 3, at: "2026-01-02" },
    ]);
    mount();
    fireEvent.click(await screen.findByText("Activity"));
    expect(await screen.findByText("Saved 1 rules")).toBeVisible();
    expect(screen.getByText("Undid 3 changes")).toBeVisible();
    click("Run rules");
    const box = await screen.findByLabelText("Apply to transaction 1");
    fireEvent.click(box);
    fireEvent.click(box);
    expect(screen.getByText("Apply 2 changes")).toBeEnabled();
});
it("switches nested comparisons without leaking the previous upper bound", async () => {
    const { user, container } = mount();
    fireEvent.click(await screen.findByText("New rule"));
    click("Group");
    const choose = async (index: number, name: string) => {
        await user.click(container.querySelectorAll(".tree .tree .gsel")[index]!);
        await user.click(screen.getByRole("option", { name }));
    };
    await choose(0, "any");
    await choose(1, "Amount");
    await choose(2, "between");
    change("Upper bound", "125");
    expect(screen.getByText(/non-negative amount/)).toBeVisible();
    await choose(1, "Account");
    await choose(1, "Direction");
    await choose(3, "income");
    await choose(1, "Date");
    await choose(2, "year");
    change("YYYY", "2026");
    expect(screen.getByPlaceholderText("YYYY")).toHaveValue("2026");
    await choose(2, "before");
    expect(screen.getAllByRole("button", { name: "Date" })).toHaveLength(2);
    await choose(2, "month");
    await choose(3, "February");
    await choose(2, "between");
    await user.click(screen.getByRole("button", { name: "End date" }));
    const date = screen.getByRole("textbox", { name: "End date" });
    fireEvent.change(date, { target: { value: "12.03.2026" } });
    fireEvent.blur(date);
    await choose(1, "Amount");
    await choose(2, "between");
    expect(screen.getByPlaceholderText("Upper bound")).toHaveValue("");
});
it("keeps reselected date bounds and blocks stale saves until an invalid edit is corrected", async () => {
    const range = { field: "date", op: "between", value: "2026-02-01", end: "2026-02-28" };
    const dated = { ...rule, when: { ...rule.when, nodes: [range] } };
    vi.mocked(engine.read).mockResolvedValue({ ...document, rules: [dated] });
    const save = vi.spyOn(engine, "save").mockImplementation(async (doc) => doc);
    const { user, container } = mount();
    await user.click(await screen.findByText("Food"));
    for (const [index, name] of ["Date", "between"].entries()) {
        await user.click(container.querySelectorAll(".tree .gsel")[index + 1]!);
        await user.click(screen.getByRole("option", { name }));
    }
    expect(screen.getByLabelText("Start date")).toHaveTextContent("01.02.2026");
    expect(screen.getByLabelText("End date")).toHaveTextContent("28.02.2026");
    expect(screen.getByLabelText("Choose start date")).toBeVisible();
    expect(screen.getByLabelText("Choose end date")).toBeVisible();
    const button = screen.getByText("Save rule");
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(screen.getByLabelText("End date"));
    await user.keyboard("31.02.2026");
    await user.click(button);
    expect(screen.getByRole("alert")).toHaveTextContent(/valid date/);
    expect(screen.getByLabelText("End date")).toHaveTextContent("31.02.2026");
    expect(button).toBeDisabled();
    expect(save).not.toHaveBeenCalled();
    await user.click(screen.getByLabelText("End date"));
    await user.keyboard("31.03.2026{Enter}");
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    expect(save).toHaveBeenCalledExactlyOnceWith({
        ...document,
        rules: [{ ...rule, when: { ...rule.when, nodes: [{ ...range, end: "2026-03-31" }] } }],
    });
});
it("shows protected and conflicting matches, retaining a failed draft and confirmation", async () => {
    const extra = { ...engine.newRule(3, "Other"), enabled: false };
    vi.mocked(engine.read).mockResolvedValue({ ...document, rules: [rule, extra] });
    vi.mocked(engine.stats).mockResolvedValue({
        total: 2,
        covered: 2,
        pending: 1,
        conflicts: 1,
        conflicting: [rule.id, extra.id],
        counts: { [rule.id]: 2, [extra.id]: 1 },
        suggestions: 0,
    });
    vi.mocked(engine.preview).mockResolvedValue({
        ...result,
        rows: [{ ...result.rows[0]!, pending: false, hits: [rule.id, extra.id] }, result.rows[1]!],
    });
    vi.spyOn(engine, "save").mockRejectedValue(new Error("Stale edit"));
    vi.spyOn(engine, "apply").mockRejectedValue(new Error("Stale run"));
    const { container } = renderUI(
        <MemoryRouter>
            <RulesPage snapshot={seed({ transactions: [tx(1, { description: "" }), tx(2)] })} />
        </MemoryRouter>,
    );
    await screen.findByText("Food");
    fireEvent.click(container.querySelector(".conflict-filter")!);
    click("Food");
    change("Rule name", "");
    expect(await screen.findByText("#1")).toBeVisible();
    expect(screen.getByText(/Protected/)).toBeVisible();
    change("Rule name", "New name");
    await waitFor(() => expect(screen.getByText("Save rule")).toBeEnabled());
    fireEvent.keyDown(screen.getByPlaceholderText("Rule name"), { key: "Enter" });
    expect(await screen.findAllByText("Stale edit")).toHaveLength(2);
    fireEvent.click(screen.getByLabelText("Close Edit rule"));
    click("Run rules");
    fireEvent.click(await screen.findByText("Apply 1 change"));
    expect(await screen.findAllByText("Stale run")).toHaveLength(2);
});
it("ranks gaps and does not infer a category from conflicting assignments", async () => {
    vi.mocked(engine.preview).mockResolvedValue({
        ...result,
        rows: [...result.rows, { ...result.rows[3]!, id: 5 }].map((r) => ({
            ...r,
            category: null,
        })),
    });
    renderUI(
        <MemoryRouter>
            <RulesPage
                snapshot={seed({
                    transactions: [1, 2, 3, 4, 5].map((id) =>
                        tx(id, { description: id < 3 ? "Bus" : "Cafe", categoryId: (id % 2) + 2 }),
                    ),
                })}
            />
        </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("Suggestions"));
    fireEvent.click((await screen.findAllByText("Review rule"))[0]!);
    expect(screen.getByPlaceholderText("Rule name")).toHaveValue("Cafe");
});
it("renders missing range endpoints and commits a calendar bound", async () => {
    const between: engine.Rule = {
        ...rule,
        when: {
            mode: "all",
            nodes: [
                { field: "amount", op: "between", value: "100" },
                { field: "date", op: "between", value: "2026-03-01" },
            ],
        },
    };
    const set = vi.fn();
    const { user, container } = renderUI(<Tree set={set} group={between.when} accounts={[]} />);
    expect(screen.getByPlaceholderText("Upper bound")).toHaveValue("");
    await user.click(container.querySelectorAll(".tx-date-cell .tx-edit")[1]!);
    const date = screen.getByRole("textbox", { name: "End date" });
    await user.type(date, "12032026{Enter}");
    expect(set).toHaveBeenCalledWith({
        mode: "all",
        nodes: [between.when.nodes[0], { ...between.when.nodes[1], end: "2026-03-12" }],
    });
});
it("shifts preceding rows when dragging upwards and restores them on cancel", async () => {
    vi.mocked(engine.read).mockResolvedValue({
        ...document,
        rules: [rule, engine.newRule(3, "Rent bill"), engine.newRule(2, "Food B")],
    });
    const { container } = mount();
    await screen.findByText("Food");
    const handle = container.querySelectorAll<HTMLElement>(".handle")[1]!;
    handle.setPointerCapture = vi.fn();
    fireEvent.pointerDown(handle, { isPrimary: true, button: 0, clientY: 100, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientY: 50 });
    const first = container.querySelector<HTMLElement>("[data-priority]")!;
    expect(first.style.transform).toContain("translateY");
    fireEvent.pointerCancel(handle);
    expect(first.style.transform).toBe("");
});
it("invalidates a pending run before saving an edited rule set", async () => {
    vi.spyOn(engine, "save").mockResolvedValue({ ...document, revision: 1 });
    mount();
    fireEvent.click(await screen.findByText("Run rules"));
    await screen.findByText("Apply 2 changes");
    fireEvent.click(screen.getByLabelText("Food"));
    expect(screen.queryByText("Apply 2 changes")).toBeNull();
    await waitFor(() => expect(screen.getByLabelText("Food")).toBeEnabled());
});
it("cancels a detached drag before and after the first move", async () => {
    vi.mocked(engine.read).mockResolvedValue({
        ...document,
        rules: [rule, engine.newRule(3, "Rent bill")],
    });
    const save = vi.spyOn(engine, "save").mockResolvedValue(document);
    for (const started of [false, true]) {
        const view = mount();
        await screen.findByText("Food");
        const handle = view.container.querySelector<HTMLElement>(".handle")!;
        handle.setPointerCapture = vi.fn();
        fireEvent.pointerDown(handle, { isPrimary: true, button: 0, clientY: 100, pointerId: 1 });
        if (started) fireEvent.pointerMove(handle, { clientY: 200 });
        const parent = handle.closest(".rule-body")!;
        view.unmount();
        if (!started) fireEvent.pointerMove(handle, { clientY: 200 });
        await waitFor(() => expect(parent.querySelector(".carried")).toBeNull());
        fireEvent.pointerUp(handle);
        expect(save).not.toHaveBeenCalled();
    }
});
it("shows range feedback and retains both draft magnitudes", () => {
    renderUI(
        <Tree
            accounts={[]}
            set={vi.fn()}
            group={{
                mode: "all",
                nodes: [{ field: "amount", op: "between", value: "200", end: "100" }],
            }}
        />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("upper bound");
    expect(screen.getByPlaceholderText("Amount")).toHaveValue("200");
});

it("runs from the server preview with no local history and keeps the list mounted", async () => {
    const apply = vi.spyOn(engine, "apply").mockResolvedValue({ updated: 1 });
    const changed = vi.fn();
    vi.mocked(engine.preview).mockResolvedValue({
        token: "fresh",
        rows: [
            {
                ...result.rows[0]!,
                tx: {
                    description: "Server purchase",
                    date: "2026-03-01",
                    amount: -1250,
                    account_id: 1,
                    currency: "RUB",
                    category_id: null,
                },
            },
        ],
    });
    const snapshot = seed({ transactions: [] });
    renderUI(
        <MemoryRouter>
            <RulesPage snapshot={snapshot} onLedgerChange={changed} />
        </MemoryRouter>,
    );
    const list = await screen.findByText("Food");
    expect(engine.preview).not.toHaveBeenCalled();
    click("Run rules");
    expect(await screen.findByText("Server purchase")).toBeVisible();
    vi.mocked(engine.stats).mockResolvedValue({ ...summary, pending: 0 });
    click("Apply 1 change");
    expect(await screen.findByText("Updated 1 transaction")).toBeVisible();
    expect(screen.getByText("Food")).toBe(list);
    expect(apply).toHaveBeenCalledWith("fresh", [1]);
    expect(changed).toHaveBeenCalledOnce();
    expect(engine.preview).toHaveBeenCalledOnce();
    expect(engine.preview).toHaveBeenCalledWith(document, "pending");
    await waitFor(() =>
        expect(screen.getByText("Ready to apply").querySelector("strong")).toHaveTextContent("0"),
    );
});

const purchase = {
    date: "2026-03-01",
    description: "Coffee",
    amount: -1201,
    account_id: 2,
    currency: "USD",
    category_id: null,
};

it("distinguishes accounts, denominations and minor units in the server confirmation", async () => {
    vi.mocked(engine.preview).mockRestore();
    const rows = [
        { ...purchase, account_id: 1, currency: "RUB" },
        purchase,
        { ...purchase, amount: -1202 },
        { ...purchase, amount: -1 },
    ].map((tx, i) => ({ ...result.rows[0]!, id: i + 1, tx }));
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(Response.json({ token: "fresh", rows }));
    const snapshot = seed({
        accounts: [{ name: "Savings" }, { name: "Travel", currency: "USD" }],
    });
    renderUI(
        <MemoryRouter>
            <RulesPage snapshot={snapshot} />
        </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("Run rules"));
    expect(await screen.findByText("Apply 4 changes")).toBeEnabled();
    for (const label of [
        "Savings · -12,01 RUB",
        "Travel · -12,01 USD",
        "Travel · -12,02 USD",
        "Travel · -0,01 USD",
    ]) {
        expect(screen.getByText(`2026-03-01 · ${label}`)).toBeVisible();
    }
});

it("recomputes coverage and suggestions when new comments stop matching", async () => {
    const rows = result.rows.slice(0, 2).map((row) => ({
        ...row,
        tx: { ...purchase, account_id: 1, currency: "RUB" },
    }));
    vi.mocked(engine.preview).mockResolvedValue({ ...result, rows });
    vi.mocked(engine.stats).mockResolvedValue({ ...summary, total: 2, suggestions: 0 });
    vi.spyOn(engine, "apply").mockResolvedValue({ updated: 2 });
    mount();
    await screen.findByText("2 of 2 transactions");
    click("Run rules");
    await screen.findByText("Apply 2 changes");
    vi.mocked(engine.stats).mockResolvedValue({
        ...summary,
        total: 2,
        covered: 0,
        pending: 0,
        counts: {},
    });
    vi.mocked(engine.preview).mockResolvedValue({
        ...result,
        rows: rows.map((row) => ({
            ...row,
            tx: { ...row.tx, category_id: 2 },
            category: null,
            pending: false,
            hits: [],
        })),
    });
    click("Apply 2 changes");
    expect(await screen.findByText("0 of 2 transactions")).toBeVisible();
    expect(screen.getByText("Suggestions").querySelector("em")).toHaveTextContent("1");
    click("Coverage");
    expect(await screen.findByText("2 uncovered transactions")).toBeVisible();
    expect(screen.getByText("Review rule")).toBeVisible();
});

it("refreshes the current Activity tab after a delayed Apply and ignores its earlier request", async () => {
    let finish!: () => void;
    vi.spyOn(engine, "apply").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({ updated: 2 });
        }),
    );
    let stale!: () => void;
    vi.mocked(engine.activity)
        .mockReturnValueOnce(
            new Promise((resolve) => {
                stale = () => resolve([]);
            }),
        )
        .mockResolvedValue([{ id: 5, at: "2026-04-04", kind: "rules.applied", count: 2 }]);
    mount();
    fireEvent.click(await screen.findByText("Run rules"));
    fireEvent.click(await screen.findByText("Apply 2 changes"));
    click("Activity");
    expect(engine.activity).toHaveBeenCalledOnce();
    await act(async () => finish());
    expect(await screen.findByText("Undo run")).toBeEnabled();
    await act(async () => stale());
    expect(screen.getByText("Undo run")).toBeEnabled();
});

it("keeps Apply success separate from a failed Activity refresh without showing stale history", async () => {
    vi.spyOn(engine, "apply").mockResolvedValue({ updated: 2 });
    vi.mocked(engine.activity)
        .mockResolvedValueOnce([])
        .mockRejectedValueOnce(new Error("Service unavailable"))
        .mockResolvedValue([{ id: 5, at: "2026-04-04", kind: "rules.applied", count: 2 }]);
    mount();
    fireEvent.click(await screen.findByText("Activity"));
    await screen.findByText("No rule activity yet.");
    click("Run rules");
    fireEvent.click(await screen.findByText("Apply 2 changes"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
        "Could not load activity: Service unavailable",
    );
    expect(screen.getByRole("status")).toHaveTextContent("Updated 2 transactions");
    expect(screen.queryByText("No rule activity yet.")).toBeNull();
    click("Retry activity");
    expect(await screen.findByText("Undo run")).toBeEnabled();
    expect(engine.apply).toHaveBeenCalledOnce();
});

it("accepts inclusive endpoints and leaves an unfinished upper bound to the completeness check", () => {
    const date = "2026-03-10";
    expect(engine.issue({ field: "date", op: "between", value: date, end: date })).toBe("");
    expect(engine.issue({ field: "date", op: "month", value: "02" })).toBe("");
    expect(engine.issue({ field: "date", op: "before", value: date })).toBe("");
    expect(engine.issue({ field: "amount", op: "between", value: "50", end: "50" })).toBe("");
    expect(engine.issue({ field: "amount", op: "between", value: "50", end: "" })).toBe("");
});
