import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { renderUI, resetStore, seed, tx, screen, waitFor } from "../../test/render.jsx";
import { api } from "../../api.js";
import { useStore } from "../../store.js";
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
        comment: "",
        hits: id <= 2 ? [rule.id] : [],
    })),
};
function mount() {
    const snapshot = seed({
        transactions: [
            tx(1, { description: "Food A" }),
            tx(2, { description: "Food B" }),
            tx(3, { description: "Cafe" }),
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
    vi.spyOn(engine, "preview").mockResolvedValue(result);
    vi.spyOn(engine, "activity").mockResolvedValue([]);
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
    await user.click(screen.getAllByRole("button", { name: "Remove condition" })[1]!);
    await waitFor(() => expect(screen.getByText("Save rule")).toBeDisabled());
});
it("keeps exact kopecks through nested amounts and rejects incomplete ranges", () => {
    const range: engine.Group = {
        mode: "any",
        nodes: [{ field: "amount", op: "between", value: "0.01", end: "19.99" }],
    };
    const nested: engine.Group = { mode: "all", nodes: [range] };
    const stored = engine.amounts(nested, true);
    expect(engine.summary(stored)).toContain("0.01 ₽ – 19.99 ₽");
    expect(engine.amounts(stored, false)).toEqual(nested);
    expect(engine.complete({ mode: "all", nodes: [engine.blank()] })).toBe(false);
});
