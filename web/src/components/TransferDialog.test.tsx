import { beforeEach, describe, expect, it, vi } from "vitest";
import TransferDialog from "./TransferDialog.jsx";
import { renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { useStore } from "../store.js";
import { buildSnapshot } from "../test/render.js";
import type { ComponentProps } from "react";
import type { UserEvent } from "@testing-library/user-event";

const accounts = buildSnapshot({
    accounts: [
        { id: 1, name: "Card", archived: false },
        { id: 2, name: "Cash", archived: false },
        { id: 3, name: "Old card", archived: true },
    ],
}).accounts;

describe("TransferDialog", () => {
    beforeEach(() => {
        resetStore();
        seed({ accounts });
    });

    const renderDialog = (props: Partial<ComponentProps<typeof TransferDialog>> = {}) =>
        renderUI(<TransferDialog accounts={accounts} onClose={vi.fn()} {...props} />);
    const fillAmount = async (user: UserEvent, amount = "12.50") => {
        await user.type(screen.getByLabelText("Amount"), amount);
    };

    it("offers only active accounts and disables an incomplete transfer", () => {
        renderDialog();
        expect(screen.getByRole("button", { name: /from.*card/i })).toBeInTheDocument();
        expect(screen.queryByText("Old card")).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
    });

    it("submits normalized values and closes after a successful transfer", async () => {
        const create = vi.spyOn(useStore.getState(), "createTransfer").mockResolvedValue("t1");
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn();
        const { user } = renderDialog({ onClose: close });
        await fillAmount(user);
        await user.type(screen.getByLabelText("Comment"), "  ATM  ");
        await user.click(screen.getByRole("button", { name: "Transfer" }));
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith({
                fromAccountId: 1,
                toAccountId: 2,
                amount: 1250,
                date: create.mock.calls[0]![0].date,
                comment: "ATM",
            }),
        );
        expect(create.mock.calls[0]![0].date).toMatch(/^\d{4}-\d{2}-\d{2}T12:00:00$/);
        expect(notify).toHaveBeenCalledWith({ title: "Transfer created", theme: "success" });
        expect(close).toHaveBeenCalledOnce();
    });

    it("keeps the action disabled for zero and invalid amounts", async () => {
        const { user } = renderDialog();
        await fillAmount(user, "0");
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
        await user.clear(screen.getByLabelText("Amount"));
        await fillAmount(user, "oops");
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
    });

    it("requires a valid date even when the accounts and amount are ready", async () => {
        const { user } = renderDialog();
        await fillAmount(user);
        const transfer = screen.getByRole("button", { name: "Transfer" });
        const date = screen.getByLabelText("Date");
        expect(transfer).toBeEnabled();
        await user.clear(date);
        expect(transfer).toBeDisabled();
        await user.type(date, "31.02.2026");
        expect(transfer).toBeDisabled();
        await user.clear(date);
        await user.type(date, "28.02.2026");
        expect(transfer).toBeEnabled();
    });

    it("prevents choosing the same account and explains why", async () => {
        const { user } = renderDialog();
        await user.click(screen.getByRole("button", { name: /to.*cash/i }));
        await user.click(await screen.findByRole("option", { name: "Card", hidden: true }));
        expect(screen.getByText("Pick two different accounts.")).toBeInTheDocument();
        await fillAmount(user);
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
    });

    it.each([false, true])(
        "transfers across the budget boundary without a category (from off budget: %s)",
        async (offBudget) => {
            const scoped = seed({
                accounts: [
                    { id: 1, name: "From", offBudget },
                    { id: 2, name: "To", offBudget: !offBudget },
                ],
                categories: [],
            });
            const create = vi.spyOn(useStore.getState(), "createTransfer").mockResolvedValue("t1");
            const { user } = renderDialog({ accounts: scoped.accounts });
            expect(screen.queryByRole("button", { name: /category/i })).not.toBeInTheDocument();
            await fillAmount(user);
            await user.click(screen.getByRole("button", { name: "Transfer" }));
            expect(create).toHaveBeenCalledOnce();
            expect(create.mock.calls[0]![0]).not.toHaveProperty("categoryId");
        },
    );

    it("requires a loaded ledger", () => {
        useStore.setState({ snapshot: null });
        expect(() => renderDialog()).toThrow("Transfer requires a loaded snapshot");
    });

    it("reports failures and leaves the dialog open", async () => {
        const error = new Error("offline");
        vi.spyOn(useStore.getState(), "createTransfer").mockRejectedValue(error);
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn();
        const { user } = renderDialog({ onClose: close });
        await fillAmount(user);
        await user.click(screen.getByRole("button", { name: "Transfer" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith({
                title: "Failed to create transfer",
                theme: "danger",
                content: "Error: offline",
            }),
        );
        expect(close).not.toHaveBeenCalled();
    });

    it("handles the empty and one-account states without allowing a transfer", async () => {
        const { unmount } = renderUI(<TransferDialog accounts={[]} onClose={vi.fn()} />);
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
        unmount();
        const { user } = renderUI(<TransferDialog accounts={[accounts[0]!]} onClose={vi.fn()} />);
        await fillAmount(user);
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
    });
});
