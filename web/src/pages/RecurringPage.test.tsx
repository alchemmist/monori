import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { useStore } from "../store.js";
import type { RecurringBody } from "../types.js";
import {
    fireEvent,
    renderUI,
    resetStore,
    screen,
    seed,
    setPath,
    waitFor,
} from "../test/render.jsx";
import RecurringPage from "./RecurringPage.jsx";

vi.mock("../api.js");

const body: RecurringBody = {
    accountId: 1,
    categoryId: 2,
    payee: "Internet provider",
    description: "Internet",
    amount: -1_500_00,
    frequency: "monthly",
    interval: 1,
    startDate: "2026-01-01",
    endDate: null,
    autoCreate: true,
};
const schedule = { ...body, id: 7, nextDate: "2026-08-01", active: true };
const result = {
    rows: [schedule],
    createdTransactionIds: [],
    dueReminderIds: [],
    materializationTruncated: false,
};

describe("RecurringPage", () => {
    beforeEach(() => {
        resetStore();
        setPath("/");
        seed();
        vi.resetAllMocks();
        vi.mocked(api.recurring).mockResolvedValue(result);
        vi.mocked(api.createRecurring).mockResolvedValue({ id: 7 });
        vi.mocked(api.updateRecurring).mockResolvedValue({ ok: true });
        vi.mocked(api.deleteRecurring).mockResolvedValue({ ok: true });
    });

    it("shows recurring transaction details", async () => {
        renderUI(<RecurringPage />);

        expect(await screen.findByText("Internet provider")).toBeInTheDocument();
        expect(screen.getByText("Card · Groceries")).toBeInTheDocument();
        expect(screen.getByText("Next: 2026-08-01")).toBeInTheDocument();
        expect(screen.getByText("automatic")).toBeInTheDocument();
        expect(document.querySelector(".recurring-row__amount")).toHaveTextContent("-1 500 ₽");
    });

    it("creates a schedule with signed minor units, then refreshes the list and ledger", async () => {
        const load = vi.fn(async () => null);
        useStore.setState({ load });
        vi.mocked(api.recurring)
            .mockResolvedValueOnce({ ...result, rows: [] })
            .mockResolvedValueOnce({ ...result, createdTransactionIds: [12] });
        const { user } = renderUI(<RecurringPage />);
        await screen.findByText("No recurring transactions yet.");
        await user.click(screen.getByRole("button", { name: "Add schedule" }));
        await user.type(screen.getByLabelText("Payee"), ` ${body.payee} `);
        await user.type(screen.getByLabelText("Description (optional)"), body.description);
        const amount = screen.getByLabelText("Amount");
        await user.clear(amount);
        const create = screen.getByRole("button", { name: "Create" });
        expect(create).toBeDisabled();
        await user.type(amount, "-1500");
        fireEvent.change(screen.getByLabelText("Starts"), { target: { value: body.startDate } });
        await user.click(create);
        expect(api.createRecurring).toHaveBeenCalledWith(body);
        expect(await screen.findByText(body.payee)).toBeVisible();
        expect(load).toHaveBeenCalledTimes(1);
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("shows completed income without a payee and announces multiple payments", async () => {
        useStore.setState({ load: vi.fn(async () => null) });
        vi.mocked(api.recurring).mockResolvedValueOnce({
            ...result,
            rows: [{ ...schedule, payee: "", active: false, amount: 1500, categoryId: null }],
            createdTransactionIds: [1, 2],
            dueReminderIds: [3, 4],
        });
        renderUI(<RecurringPage />);
        expect(await screen.findByText("Recurring transaction")).toBeVisible();
        expect(screen.getByText("Completed")).toBeVisible();
        expect(screen.getByRole("button", { name: "Edit schedule" })).toBeVisible();
        expect(screen.getByRole("button", { name: "Delete schedule" })).toBeVisible();
        expect(document.querySelector(".recurring-row__amount")).toHaveClass("income");
        expect(useStore.getState().toast?.title).toBe("2 recurring transactions created");
        expect(await screen.findByText("2 recurring transactions are due")).toBeVisible();
    });

    it("keeps the form open after a failed creation", async () => {
        vi.mocked(api.createRecurring).mockRejectedValueOnce(new Error("offline"));
        const { user } = renderUI(<RecurringPage />);
        await user.click(screen.getByRole("button", { name: "Add schedule" }));
        await user.type(screen.getByLabelText("Amount"), "150");
        await user.click(screen.getByRole("button", { name: "Create" }));
        expect(useStore.getState().toast?.title).toBe("Failed to create schedule");
        expect(screen.getByRole("dialog")).toBeVisible();
    });

    it("edits the selected schedule without sending read-only fields", async () => {
        const { user } = renderUI(<RecurringPage />);
        await user.click(await screen.findByRole("button", { name: "Edit Internet provider" }));
        expect(screen.getByLabelText("Starts")).toHaveValue("01.01.2026");
        expect(screen.getByRole("button", { name: "Choose Starts" })).toBeVisible();
        expect(screen.getByRole("button", { name: "Choose Ends (optional)" })).toBeVisible();
        await user.click(screen.getByRole("button", { name: /Frequency/ }));
        await user.click(await screen.findByRole("option", { name: "Weekly", hidden: true }));
        const interval = screen.getByLabelText("Every");
        const save = screen.getByRole("button", { name: "Save changes" });
        for (const value of ["", "-1", "1.5", "367", "1e999"]) {
            fireEvent.change(interval, { target: { value } });
            expect(save).toBeDisabled();
            expect(interval).toHaveAccessibleErrorMessage("Enter a whole number from 1 to 366.");
        }
        await user.clear(interval);
        await user.type(interval, "2");
        await user.click(screen.getByLabelText("Create transactions automatically"));
        const updated = { ...body, frequency: "weekly", interval: 2, autoCreate: false } as const;
        vi.mocked(api.recurring).mockResolvedValueOnce({
            ...result,
            rows: [{ ...schedule, ...updated }],
        });
        await user.click(save);
        expect(api.updateRecurring).toHaveBeenCalledWith(schedule.id, updated);
        expect(api.createRecurring).not.toHaveBeenCalled();
        expect(await screen.findByText("reminder")).toBeVisible();
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("keeps an uncategorized schedule and its changes open when saving fails", async () => {
        vi.mocked(api.recurring).mockResolvedValueOnce({
            ...result,
            rows: [{ ...schedule, categoryId: null }],
        });
        vi.mocked(api.updateRecurring).mockRejectedValueOnce(new Error("invalid start date"));
        const { user } = renderUI(<RecurringPage />);
        await user.click(await screen.findByRole("button", { name: "Edit Internet provider" }));
        await user.type(screen.getByLabelText("Payee"), " Ltd");
        await user.click(screen.getByRole("button", { name: "Save changes" }));
        expect(api.updateRecurring).toHaveBeenCalledWith(7, {
            ...body,
            categoryId: null,
            payee: "Internet provider Ltd",
        });
        expect(screen.getByLabelText("Payee")).toHaveValue("Internet provider Ltd");
        expect(useStore.getState().toast?.title).toBe("Failed to update schedule");
    });

    it("submits the category shown immediately after the amount changes sign", async () => {
        const { user } = renderUI(<RecurringPage />);
        await user.click(await screen.findByRole("button", { name: "Edit Internet provider" }));
        const amount = screen.getByLabelText("Amount");
        await user.clear(amount);
        await user.type(amount, "50");
        expect(screen.getByRole("button", { name: /Category/ })).toHaveTextContent("Salary");
        await user.click(screen.getByRole("button", { name: "Save changes" }));
        expect(api.updateRecurring).toHaveBeenCalledWith(7, {
            ...body,
            amount: 5000,
            categoryId: 1,
        });
    });

    it("filters categories by direction and rejects an end before the start", async () => {
        seed({
            accounts: [
                { id: 1, name: "Card" },
                { id: 2, name: "Cash" },
            ],
        });
        const { user } = renderUI(<RecurringPage />);
        await user.click(await screen.findByRole("button", { name: "Edit Internet provider" }));
        await user.click(screen.getByRole("button", { name: /Account/ }));
        await user.click(await screen.findByRole("option", { name: "Cash", hidden: true }));
        const amount = screen.getByLabelText("Amount");
        await user.clear(amount);
        await user.type(amount, "123.45");
        expect(screen.getByRole("button", { name: /Category/ })).toHaveTextContent("Salary");
        await user.click(screen.getByRole("button", { name: /Category/ }));
        await user.click(
            await screen.findByRole("option", { name: "Uncategorized", hidden: true }),
        );
        const end = screen.getByLabelText("Ends (optional)");
        const save = screen.getByRole("button", { name: "Save changes" });
        fireEvent.change(end, { target: { value: "31.02.2026" } });
        expect(save).toBeDisabled();
        fireEvent.change(end, { target: { value: "2025-12-31" } });
        expect(save).toBeDisabled();
        fireEvent.change(end, { target: { value: "2026-01-31" } });
        await user.click(save);
        expect(api.updateRecurring).toHaveBeenCalledWith(7, {
            ...body,
            accountId: 2,
            amount: 12345,
            categoryId: null,
            endDate: "2026-01-31",
        });
    });

    it("discards edits on cancel and keeps the row after a failed delete", async () => {
        vi.spyOn(window, "confirm").mockReturnValueOnce(true);
        vi.mocked(api.deleteRecurring).mockRejectedValueOnce(new Error("offline"));
        const { user } = renderUI(<RecurringPage />);
        await user.click(await screen.findByRole("button", { name: "Edit Internet provider" }));
        await user.click(screen.getByRole("button", { name: "Cancel" }));
        expect(api.updateRecurring).not.toHaveBeenCalled();
        await user.click(screen.getByRole("button", { name: "Delete Internet provider" }));
        expect(useStore.getState().toast?.title).toBe("Failed to delete schedule");
        expect(screen.getByText(body.payee)).toBeVisible();
    });

    it("reports a failed schedule read", async () => {
        vi.mocked(api.recurring).mockRejectedValueOnce(new Error("offline"));
        renderUI(<RecurringPage />);
        await waitFor(() =>
            expect(useStore.getState().toast?.title).toBe("Failed to load schedules"),
        );
    });

    it("only deletes a schedule and removes its row after confirmation", async () => {
        const confirm = vi
            .spyOn(window, "confirm")
            .mockReturnValueOnce(false)
            .mockReturnValueOnce(true);
        const { user } = renderUI(<RecurringPage />);
        await screen.findByText("Internet provider");

        await user.click(screen.getByRole("button", { name: "Delete Internet provider" }));

        expect(confirm).toHaveBeenCalledWith(
            "Delete Internet provider? Existing transactions will stay.",
        );
        expect(api.deleteRecurring).not.toHaveBeenCalled();
        await user.click(screen.getByRole("button", { name: "Delete Internet provider" }));
        expect(api.deleteRecurring).toHaveBeenCalledWith(7);
        await waitFor(() =>
            expect(screen.queryByText("Internet provider")).not.toBeInTheDocument(),
        );
    });
});
