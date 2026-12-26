import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { useStore } from "../store.js";
import type { RecurringBody } from "../types.js";
import {
    act,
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

    it("waits for the ledger before displaying schedules", async () => {
        useStore.setState({ snapshot: null });
        renderUI(<RecurringPage />);
        expect(screen.queryByText("Recurring transactions")).not.toBeInTheDocument();
        await act(async () => {
            seed();
        });
        expect(await screen.findByText(body.payee)).toBeVisible();
    });

    it("shows recurring transaction details", async () => {
        renderUI(<RecurringPage />);
        expect(screen.queryByText("No recurring transactions yet.")).not.toBeInTheDocument();

        expect(await screen.findByText("Internet provider")).toBeInTheDocument();
        expect(screen.getByText("Card · Groceries")).toBeInTheDocument();
        expect(screen.queryByText("No recurring transactions yet.")).not.toBeInTheDocument();
        expect(screen.getByText("monthly")).toBeVisible();
        expect(screen.getByText("Next: 2026-08-01")).toBeInTheDocument();
        expect(document.querySelector(".recurring-row__amount")).toHaveClass("expense");
        expect(screen.getByText("automatic")).toBeInTheDocument();
        expect(document.querySelector(".recurring-row__amount")).toHaveTextContent("-1 500 ₽");
    });

    it("creates a schedule with signed minor units, then refreshes the list and ledger", async () => {
        const load = vi.fn(async () => null);
        useStore.setState({ load });
        vi.mocked(api.recurring).mockResolvedValueOnce({ ...result, rows: [] });
        let refresh!: (value: Awaited<ReturnType<typeof api.recurring>>) => void;
        vi.mocked(api.recurring).mockReturnValueOnce(
            new Promise((resolve) => {
                refresh = resolve;
            }),
        );
        const { user } = renderUI(<RecurringPage />);
        await screen.findByText("No recurring transactions yet.");
        expect(document.querySelector(".recurring-list")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Add schedule" }));
        await user.type(screen.getByLabelText("Payee"), ` ${body.payee} `);
        await user.type(screen.getByLabelText("Description (optional)"), ` ${body.description} `);
        const amount = screen.getByLabelText("Amount");
        expect(amount).toHaveValue("-10");
        await user.clear(amount);
        expect(screen.getByRole("button", { name: /Category/ })).toHaveTextContent("Groceries");
        const create = screen.getByRole("button", { name: "Create" });
        expect(create).toBeDisabled();
        await user.type(amount, "-");
        expect(create).toBeDisabled();
        await user.type(amount, "1500");
        await user.clear(screen.getByLabelText("Starts"));
        expect(create).toBeDisabled();
        fireEvent.change(screen.getByLabelText("Starts"), { target: { value: body.startDate } });
        await user.click(create);
        expect(api.createRecurring).toHaveBeenCalledWith(body);
        expect(screen.queryByText("No recurring transactions yet.")).not.toBeInTheDocument();
        await act(async () => refresh({ ...result, createdTransactionIds: [12] }));
        expect(await screen.findByText(body.payee)).toBeVisible();
        expect(useStore.getState().toast?.title).toBe("1 recurring transaction created");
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
        expect(screen.getByText("Card · Uncategorized")).toBeVisible();
        expect(screen.getByRole("button", { name: "Edit schedule" })).toBeVisible();
        expect(screen.getByRole("button", { name: "Delete schedule" })).toBeVisible();
        expect(document.querySelector(".recurring-row__amount")).toHaveClass("income");
        expect(useStore.getState().toast?.title).toBe("2 recurring transactions created");
        expect(await screen.findByText("2 recurring transactions are due")).toBeVisible();
    });

    it("cannot create a schedule with only archived accounts and categories", async () => {
        seed({
            accounts: [{ id: 1, name: "Closed", archived: true }],
            categories: [{ id: 2, groupId: 2, name: "Retired", archived: true }],
        });
        const { user } = renderUI(<RecurringPage />);
        await user.click(screen.getByRole("button", { name: "Add schedule" }));
        expect(screen.getByRole("button", { name: /Account/ })).not.toHaveTextContent("Closed");
        expect(screen.getByRole("button", { name: /Category/ })).toHaveTextContent("Uncategorized");
        expect(screen.getByRole("button", { name: "Create" })).toBeDisabled();
    });

    it("keeps only the assigned archived options and end date while editing", async () => {
        seed({
            accounts: [
                { id: 1, name: "Closed", archived: true },
                { id: 2, name: "Other account", archived: true },
            ],
            categories: [
                { id: 2, groupId: 2, name: "Retired", archived: true },
                { id: 3, groupId: 2, name: "Other category", archived: true },
            ],
        });
        vi.mocked(api.recurring).mockResolvedValueOnce({
            ...result,
            rows: [{ ...schedule, endDate: "2027-01-31" }],
        });
        const { user } = renderUI(<RecurringPage />);
        await user.click(await screen.findByRole("button", { name: "Edit Internet provider" }));
        expect(screen.getByLabelText("Ends (optional)")).toHaveValue("31.01.2027");
        for (const [label, selected, excluded] of [
            [/Account/, "Closed", "Other account"],
            [/Category/, "Retired", "Other category"],
        ] as const) {
            const field = screen.getByRole("button", { name: label });
            expect(field).toHaveTextContent(selected);
            await user.click(field);
            expect(
                await screen.findByRole("option", { name: selected, hidden: true }),
            ).toBeInTheDocument();
            expect(
                screen.queryByRole("option", { name: excluded, hidden: true }),
            ).not.toBeInTheDocument();
            await user.keyboard("{Escape}");
        }
    });

    it("submits the chosen expense category only once while a request is pending", async () => {
        vi.mocked(api.updateRecurring).mockReturnValueOnce(new Promise(() => {}));
        const { user } = renderUI(<RecurringPage />);
        await user.click(await screen.findByRole("button", { name: "Edit Internet provider" }));
        await user.click(screen.getByRole("button", { name: /Category/ }));
        await user.click(await screen.findByRole("option", { name: "Rent", hidden: true }));
        const save = screen.getByRole("button", { name: "Save changes" });
        await user.click(save);
        expect(save).toBeDisabled();
        await user.click(save);
        expect(api.updateRecurring).toHaveBeenCalledTimes(1);
        expect(api.updateRecurring).toHaveBeenCalledWith(7, { ...body, categoryId: 3 });
    });

    it("keeps the form open after a failed creation", async () => {
        vi.mocked(api.createRecurring).mockRejectedValueOnce(new Error("offline"));
        const { user } = renderUI(<RecurringPage />);
        await user.click(screen.getByRole("button", { name: "Add schedule" }));
        await user.type(screen.getByLabelText("Amount"), "150");
        await user.click(screen.getByRole("button", { name: "Create" }));
        expect(useStore.getState().toast?.title).toBe("Failed to create schedule");
        expect(screen.getByRole("dialog")).toBeVisible();
        expect(screen.getByRole("button", { name: "Create" })).toBeEnabled();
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
        fireEvent.change(interval, { target: { value: "366" } });
        expect(save).toBeEnabled();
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
        expect(screen.getByText("Every 2 weekly")).toBeVisible();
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
        fireEvent.change(end, { target: { value: body.startDate } });
        expect(save).toBeEnabled();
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
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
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
        vi.mocked(api.recurring).mockResolvedValueOnce({
            ...result,
            rows: [schedule, { ...schedule, id: 8, payee: "Club", amount: 0 }],
        });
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
        expect(screen.getByText("Club")).toBeVisible();
        expect(document.querySelector(".recurring-row__amount")).not.toHaveClass("expense");
    });
});
