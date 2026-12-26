import { PALETTE } from "../pages/chartTheme.js";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AllocationBar from "./AllocationBar.jsx";
import SplitTransactionTab from "./SplitTransactionTab.jsx";
import { fireEvent, renderUI, resetStore, screen, seed, tx, waitFor } from "../test/render.jsx";
import { useStore } from "../store.js";
import type { Transaction } from "../types.js";
import type { UserEvent } from "@testing-library/user-event";

const expense = (patch: Partial<Transaction> = {}) =>
    tx(42, { amount: -1_000, description: "Market", splits: [], ...patch });

describe("SplitTransactionTab", () => {
    beforeEach(() => {
        resetStore();
        seed();
    });

    const renderDialog = (transaction: Transaction | null = expense(), onClose = vi.fn()) => ({
        onClose,
        ...renderUI(<SplitTransactionTab transaction={transaction} onClose={onClose} />),
    });

    const chooseCategories = async (user: UserEvent) => {
        await user.click(screen.getAllByRole("button", { name: "Category" })[0]!);
        await user.click(screen.getByRole("option", { name: "Groceries" }));
        await user.click(screen.getAllByRole("button", { name: "Category" })[0]!);
        await user.click(screen.getByRole("option", { name: "Rent" }));
    };

    it("keeps the allocation bar visible and balances manual amount entry", async () => {
        const { user, container } = renderDialog(expense({ currency: "EUR" }));
        expect(screen.getByText("-10 €")).toBeInTheDocument();
        expect(
            container.querySelector<HTMLElement>(".ui-tab")!.style.getPropertyValue("--ui-tab-w"),
        ).toBe("50vw");
        const first = screen.getByLabelText("Part 1 amount");
        const second = screen.getByLabelText("Part 2 amount");
        expect(first).toHaveValue("5");
        expect(second).toHaveValue("5");
        expect(screen.getByLabelText("Boundary between parts 1 and 2")).toBeInTheDocument();

        await user.clear(first);
        expect(screen.getByLabelText("Boundary between parts 1 and 2")).toBeInTheDocument();
        await user.type(first, "6");
        expect(first).toHaveValue("6");
        expect(second).toHaveValue("4");
        expect(screen.getByText("Fully assigned")).toBeInTheDocument();
    });

    it("does not reset draft amounts when the same transaction object is rebuilt", async () => {
        const transaction = expense();
        const { user, rerender } = renderDialog(transaction);
        const first = screen.getByLabelText("Part 1 amount");
        await user.clear(first);
        await user.type(first, "6");

        rerender(<SplitTransactionTab transaction={{ ...transaction }} onClose={vi.fn()} />);

        expect(screen.getByLabelText("Part 1 amount")).toHaveValue("6");
        expect(screen.getByLabelText("Part 2 amount")).toHaveValue("4");
    });

    it("uses the id for a blank description and ignores a plain pointer down", () => {
        renderDialog(expense({ description: "" }));
        expect(screen.getByTitle("Expand Split · #42")).toBeInTheDocument();
        fireEvent.pointerDown(screen.getByRole("slider"), { button: 0 });
        expect(screen.getByLabelText("Part 1 amount")).toHaveValue("5");
    });
    it("skips duplicate clamped offsets and keeps the drag origin when reversing", () => {
        const onChange = vi.fn();
        renderUI(
            <AllocationBar
                amounts={[20, 30, 50]}
                total={100}
                colors={PALETTE}
                onChange={onChange}
            />,
        );
        const thumb = screen.getAllByRole("slider")[0]!;
        vi.spyOn(thumb, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 118, 20));
        fireEvent.pointerDown(thumb, { shiftKey: true, button: 0, clientX: 20 });
        for (const clientX of [20, 80, 100, 20]) fireEvent.pointerMove(thumb, { clientX });
        expect(onChange.mock.calls).toEqual([[[69, 30, 1]], [[20, 30, 50]]]);
    });
    it("moves all dividers together with Shift and stops at one kopeck on either side", async () => {
        const { user } = renderDialog();
        const add = screen.getByRole("button", { name: "Add part" });
        await user.click(add);
        await user.click(add);
        const sliders = screen.getAllByRole<HTMLInputElement>("slider");
        const positions = () => sliders.map((input) => input.valueAsNumber);
        const middle = sliders[1]!;
        vi.spyOn(middle, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 519, 20));
        fireEvent.pointerDown(middle, { shiftKey: true, button: 0, clientX: 500 });
        fireEvent.pointerMove(middle, { clientX: 550 });
        expect(positions()).toEqual([350, 600, 850]);
        fireEvent.pointerMove(middle, { clientX: 999 });
        expect(positions()).toEqual([499, 749, 999]);
        expect(screen.getByLabelText("Part 4 amount")).toHaveValue("0,01");
        fireEvent.pointerMove(middle, { clientX: 1 });
        expect(positions()).toEqual([1, 251, 501]);
        fireEvent.pointerUp(middle);
        fireEvent.change(middle, { target: { value: "300" } });
        expect(positions()).toEqual([1, 300, 501]);
    });

    it("moves a removed middle amount to its actual successor, not the old array index", async () => {
        const { user } = renderDialog(
            expense({
                splits: [
                    { id: 1, categoryId: 2, amount: -100, comment: "first" },
                    { id: 2, categoryId: 3, amount: -200, comment: "middle" },
                    { id: 3, categoryId: 2, amount: -700, comment: "last" },
                ],
            }),
        );
        await user.click(screen.getByLabelText("Remove part 2"));
        expect(screen.getByLabelText("Part 1 amount")).toHaveValue("1");
        expect(screen.getByLabelText("Part 2 amount")).toHaveValue("9");
    });

    it("updates numeric fields from the bar and manages extra parts", async () => {
        const { user } = renderDialog();
        fireEvent.change(screen.getByLabelText("Boundary between parts 1 and 2"), {
            target: { value: "700" },
        });
        expect(screen.getByLabelText("Part 1 amount")).toHaveValue("7");
        expect(screen.getByLabelText("Part 2 amount")).toHaveValue("3");

        await user.click(screen.getByRole("button", { name: "Add part" }));
        expect(screen.getByLabelText("Part 3 amount")).toHaveValue("3,34");
        expect(screen.getAllByRole("slider")).toHaveLength(2);
        fireEvent.change(screen.getByLabelText("Part 3 amount"), {
            target: { value: "99999999999999999999" },
        });
        await user.click(screen.getByLabelText("Remove part 2"));
        expect(screen.queryByLabelText("Part 3 amount")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Split evenly" }));
        expect(screen.getByLabelText("Part 1 amount")).toHaveValue("5");
    });

    it("saves expense parts with an automatic sign", async () => {
        const replace = vi
            .spyOn(useStore.getState(), "replaceTransactionSplits")
            .mockResolvedValue([]);
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn();
        const { user } = renderDialog(expense(), close);
        await chooseCategories(user);
        await user.type(screen.getByLabelText("Part 1 comment"), " food ");
        await user.click(screen.getByRole("button", { name: "Save split" }));
        await waitFor(() =>
            expect(replace).toHaveBeenCalledWith(42, [
                { categoryId: 2, amount: -500, comment: "food" },
                { categoryId: 3, amount: -500, comment: "" },
            ]),
        );
        expect(notify).toHaveBeenCalledWith({ title: "Transaction split", theme: "success" });
        expect(close).toHaveBeenCalledOnce();
    });

    it("loads and removes an existing split", async () => {
        const replace = vi
            .spyOn(useStore.getState(), "replaceTransactionSplits")
            .mockResolvedValue([]);
        const close = vi.fn();
        const transaction = expense({
            splits: [
                { id: 1, categoryId: 2, amount: -300, comment: "one" },
                { id: 2, categoryId: 3, amount: -700, comment: "two" },
            ],
        });
        const { user } = renderDialog(transaction, close);
        expect(screen.getByLabelText("Part 1 amount")).toHaveValue("3");
        await user.click(screen.getByRole("button", { name: "Remove split" }));
        await waitFor(() => expect(replace).toHaveBeenCalledWith(42, []));
        expect(close).toHaveBeenCalledOnce();
    });

    it("reports save and removal failures", async () => {
        vi.spyOn(useStore.getState(), "replaceTransactionSplits").mockRejectedValue(
            new Error("offline"),
        );
        const notify = vi.spyOn(useStore.getState(), "notify");
        const transaction = expense({
            splits: [
                { id: 1, categoryId: 2, amount: -500, comment: "" },
                { id: 2, categoryId: 3, amount: -500, comment: "" },
            ],
        });
        const { user } = renderDialog(transaction);
        await user.click(screen.getByRole("button", { name: "Save split" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Failed to split transaction" }),
            ),
        );
        await user.click(screen.getByRole("button", { name: "Remove split" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Failed to remove split" }),
            ),
        );
    });

    it("renders nothing without a transaction", () => {
        renderDialog(null);
        expect(screen.queryByText(/Split ·/)).not.toBeInTheDocument();
    });

    it("does not render allocation controls for an amount too small to split", () => {
        renderDialog(expense({ amount: 0 }));
        expect(
            screen.getByText("This transaction amount is too small to split."),
        ).toBeInTheDocument();
        expect(screen.queryByRole("slider")).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Save split" })).not.toBeInTheDocument();
    });
});

it("resubmits durable identities when editing existing allocations", async () => {
    resetStore();
    seed();
    const replace = vi.spyOn(useStore.getState(), "replaceTransactionSplits").mockResolvedValue([]);
    const parts = [
        { uid: "a", categoryId: 2, amount: -300, comment: "" },
        { uid: "b", categoryId: 3, amount: -700, comment: "" },
    ];
    const { user } = renderUI(
        <SplitTransactionTab
            transaction={expense({ splits: parts.map((p, id) => ({ ...p, id: id + 1 })) })}
            onClose={vi.fn()}
        />,
    );
    await user.click(screen.getByRole("button", { name: "Save split" }));
    expect(replace).toHaveBeenCalledWith(42, parts);
});
