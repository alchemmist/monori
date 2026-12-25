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

    it("prevents choosing the same account and explains why", async () => {
        const { user } = renderDialog();
        await user.click(screen.getByRole("button", { name: /to.*cash/i }));
        await user.click(await screen.findByRole("option", { name: "Card", hidden: true }));
        expect(screen.getByText("Pick two different accounts.")).toBeInTheDocument();
        await fillAmount(user);
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
    });

    it.each([false, true])(
        "requires the budget-side category when incoming=%s",
        async (incoming) => {
            const scoped = buildSnapshot({
                accounts: [
                    { id: 1, name: "From", type: "cash", offBudget: incoming },
                    { id: 2, name: "To", type: "cash", offBudget: !incoming },
                ],
                groups: [
                    { id: 1, kind: "income" },
                    { id: 2, kind: "expense" },
                ],
                categories: [
                    { id: 1, name: "Withdrawal", groupId: 1 },
                    { id: 2, name: "Savings", groupId: 2 },
                    { id: 3, name: "Missing group", groupId: 99 },
                    { id: 4, name: "Archived", groupId: 2, archived: true },
                    { id: 5, name: "Another option", groupId: incoming ? 1 : 2 },
                ],
            });
            seed(scoped);
            const create = vi
                .spyOn(useStore.getState(), "createTransfer")
                .mockResolvedValue("tracking");
            const { user } = renderDialog({ accounts: scoped.accounts });
            await fillAmount(user);
            expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
            await user.click(
                screen.getByRole("button", {
                    name: incoming ? /income category/i : /budget category/i,
                }),
            );
            expect(
                screen.queryByRole("option", { name: /Missing group|Archived/, hidden: true }),
            ).not.toBeInTheDocument();
            await user.click(
                await screen.findByRole("option", {
                    name: incoming ? "Withdrawal" : "Savings",
                    hidden: true,
                }),
            );
            await user.click(screen.getByRole("button", { name: "Transfer" }));
            await waitFor(() =>
                expect(create).toHaveBeenCalledWith(
                    expect.objectContaining({ categoryId: incoming ? 1 : 2 }),
                ),
            );
        },
    );

    it("updates the budget direction when changing the source", async () => {
        const scoped = buildSnapshot({
            accounts: [
                { id: 1, name: "Card" },
                { id: 2, name: "Cash" },
                { id: 3, name: "Vault", type: "savings", offBudget: true },
            ],
        });
        const { user } = renderDialog({ accounts: scoped.accounts });
        await user.click(screen.getByRole("button", { name: /from.*card/i }));
        await user.click(await screen.findByRole("option", { name: "Vault", hidden: true }));
        expect(screen.getByRole("button", { name: /income category/i })).toBeInTheDocument();
    });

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
