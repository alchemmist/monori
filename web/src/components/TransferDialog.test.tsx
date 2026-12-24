import { act } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TransferDialog from "./TransferDialog.jsx";
import { fireEvent, renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { useStore } from "../store.js";
import { api } from "../api.js";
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

    it("handles the empty and one-account states without allowing a transfer", () => {
        const { unmount } = renderUI(<TransferDialog accounts={[]} onClose={vi.fn()} />);
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
        unmount();
        renderUI(<TransferDialog accounts={[accounts[0]!]} onClose={vi.fn()} />);
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
    });

    it("uses the selected day's rate for a cross-currency transfer", async () => {
        const mixed = buildSnapshot({
            accounts: [
                { id: 1, name: "Rubles", currency: "RUB", archived: false },
                { id: 2, name: "Dollars", currency: "USD", archived: false },
            ],
        }).accounts;
        vi.spyOn(api, "rates").mockResolvedValue({ rates: [{ code: "USD", rate: 90 }] });
        const create = vi.spyOn(useStore.getState(), "createTransfer").mockResolvedValue("t1");
        const { user } = renderUI(<TransferDialog accounts={mixed} onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Sent (RUB)"), "900");
        expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "10");
        await user.click(screen.getByRole("button", { name: "Transfer" }));
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith(
                expect.objectContaining({ amount: 90_000, toAmount: 1_000 }),
            ),
        );
    });

    it("does not suggest a received amount while the sent amount is nonsense", async () => {
        const mixed = buildSnapshot({
            accounts: [
                { id: 1, name: "Rubles", currency: "RUB", archived: false },
                { id: 2, name: "Dollars", currency: "USD", archived: false },
            ],
        }).accounts;
        vi.spyOn(api, "rates").mockResolvedValue({ rates: [{ code: "USD", rate: 90 }] });
        const create = vi.spyOn(useStore.getState(), "createTransfer");
        const { user } = renderUI(<TransferDialog accounts={mixed} onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Sent (RUB)"), "-");
        expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "");
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
        expect(create).not.toHaveBeenCalled();
    });

    it("accepts an explicit received amount when a dated rate is unavailable", async () => {
        const mixed = buildSnapshot({
            accounts: [
                { id: 1, name: "Rubles", currency: "RUB", archived: false },
                { id: 2, name: "Dollars", currency: "USD", archived: false },
            ],
        }).accounts;
        vi.spyOn(api, "rates").mockResolvedValue({ rates: [] });
        const create = vi.spyOn(useStore.getState(), "createTransfer").mockResolvedValue("t1");
        const { user } = renderUI(<TransferDialog accounts={mixed} onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Sent (RUB)"), "90");
        expect(
            await screen.findByText(/No exchange rate is available for this date/),
        ).toBeInTheDocument();
        await user.type(screen.getByLabelText("Received (USD)"), "1.25");
        await user.click(screen.getByRole("button", { name: "Transfer" }));
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith(expect.objectContaining({ toAmount: 125 })),
        );
    });
    it("does not use snapshot rates when the selected date cannot be loaded", async () => {
        const mixed = buildSnapshot({
            accounts: [
                { id: 1, currency: "RUB", archived: false },
                { id: 2, currency: "USD", archived: false },
            ],
            rates: [{ code: "USD", rate: 80 }],
        });
        useStore.setState({ snapshot: mixed });
        vi.spyOn(api, "rates").mockRejectedValue(new Error("offline"));
        const { user } = renderUI(<TransferDialog accounts={mixed.accounts} onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Sent (RUB)"), "80000");
        expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "");
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
        await user.type(screen.getByLabelText("Received (USD)"), "1000");
        expect(screen.getByRole("button", { name: "Transfer" })).toBeEnabled();
    });
    it.each(["success", "failure"])(
        "ignores a stale date request after its %s",
        async (outcome) => {
            let resolveOld!: (value: { rates: Array<{ code: string; rate: number }> }) => void;
            let rejectOld!: (error: Error) => void;
            const old = new Promise<{ rates: Array<{ code: string; rate: number }> }>(
                (resolve, reject) => {
                    resolveOld = resolve;
                    rejectOld = reject;
                },
            );
            vi.spyOn(api, "rates")
                .mockReturnValueOnce(old)
                .mockResolvedValue({ rates: [{ code: "USD", rate: 80 }] });
            const mixed = buildSnapshot({
                accounts: [
                    { id: 1, currency: "RUB" },
                    { id: 2, currency: "USD" },
                ],
            }).accounts;
            const { user } = renderUI(<TransferDialog accounts={mixed} onClose={vi.fn()} />);
            fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-07-01" } });
            await user.type(screen.getByLabelText("Sent (RUB)"), "80000");
            expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "1000");
            await act(async () => {
                if (outcome === "success") resolveOld({ rates: [{ code: "USD", rate: 100 }] });
                else rejectOld(new Error("old request failed"));
            });
            expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "1000");
            expect(screen.queryByText(/No exchange rate/)).not.toBeInTheDocument();
        },
    );

    it("refreshes the suggestion after shared rates change", async () => {
        const mixed = buildSnapshot({
            accounts: [
                { id: 1, currency: "RUB" },
                { id: 2, currency: "USD" },
            ],
            rates: [{ code: "USD", rate: 80 }],
        });
        useStore.setState({ snapshot: mixed });
        const rates = vi
            .spyOn(api, "rates")
            .mockResolvedValueOnce({ rates: [{ code: "USD", rate: 80 }] })
            .mockResolvedValueOnce({ rates: [{ code: "USD", rate: 100 }] });
        const { user } = renderUI(<TransferDialog accounts={mixed.accounts} onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Sent (RUB)"), "80000");
        expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "1000");
        await act(async () => {
            useStore.setState({ snapshot: { ...mixed, rates: [{ code: "USD", rate: 100 }] } });
        });
        await waitFor(() => expect(rates).toHaveBeenCalledTimes(2));
        expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "800");
    });

    it.each([
        ["0", "1"],
        ["1", "0"],
        ["-1", "1"],
        ["1", "-"],
    ])("rejects invalid cross-currency legs %s and %s", async (sent, received) => {
        vi.spyOn(api, "rates").mockResolvedValue({ rates: [{ code: "USD", rate: 80 }] });
        const mixed = buildSnapshot({
            accounts: [
                { id: 1, currency: "RUB" },
                { id: 2, currency: "USD" },
            ],
        }).accounts;
        const { user } = renderUI(<TransferDialog accounts={mixed} onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Sent (RUB)"), sent);
        await user.type(screen.getByLabelText("Received (USD)"), received);
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
    });

    it("keeps same-currency transfers independent of rate availability", async () => {
        useStore.setState({ snapshot: null });
        vi.spyOn(api, "rates").mockResolvedValue({ rates: [] });
        const create = vi.spyOn(useStore.getState(), "createTransfer").mockResolvedValue("t1");
        const { user } = renderDialog();
        await fillAmount(user, "10");
        expect(screen.queryByLabelText(/Received/)).not.toBeInTheDocument();
        expect(screen.queryByText(/No exchange rate/)).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Transfer" }));
        expect(create).toHaveBeenCalledWith(expect.objectContaining({ amount: 1000 }));
        expect(create.mock.calls[0]![0]).not.toHaveProperty("toAmount");
    });
    it.each([1, 2])(
        "disables a transfer when selected account %s becomes unavailable",
        async (removed) => {
            vi.spyOn(api, "rates").mockResolvedValue({ rates: [{ code: "USD", rate: 80 }] });
            const mixed = buildSnapshot({
                accounts: [
                    { id: 1, name: "Rubles", currency: "RUB" },
                    { id: 2, name: "Dollars", currency: "USD" },
                ],
            }).accounts;
            const close = vi.fn();
            const { user, rerender } = renderUI(
                <TransferDialog accounts={mixed} onClose={close} />,
            );
            await user.type(screen.getByLabelText("Sent (RUB)"), "80");
            await user.type(screen.getByLabelText("Received (USD)"), "1");
            expect(screen.getByRole("button", { name: "Transfer" })).toBeEnabled();
            rerender(
                <TransferDialog
                    accounts={mixed.filter((account) => account.id !== removed)}
                    onClose={close}
                />,
            );
            expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
        },
    );

    it("ignores the received override after switching back to the same currency", async () => {
        vi.spyOn(api, "rates").mockResolvedValue({ rates: [{ code: "USD", rate: 80 }] });
        const mixed = buildSnapshot({
            accounts: [
                { id: 1, name: "Rubles", currency: "RUB" },
                { id: 2, name: "Dollars", currency: "USD" },
                { id: 3, name: "Cash", currency: "RUB" },
            ],
        }).accounts;
        const { user } = renderUI(<TransferDialog accounts={mixed} onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Sent (RUB)"), "80");
        await user.type(screen.getByLabelText("Received (USD)"), "0");
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: /To.*Dollars/ }));
        await user.click(await screen.findByRole("option", { name: "Cash", hidden: true }));
        expect(screen.queryByLabelText(/Received/)).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Transfer" })).toBeEnabled();
    });

    it("clears a same-day quote when refreshing it fails", async () => {
        const mixed = buildSnapshot({
            accounts: [
                { id: 1, currency: "RUB" },
                { id: 2, currency: "USD" },
            ],
            rates: [{ code: "USD", rate: 80 }],
        });
        useStore.setState({ snapshot: mixed });
        vi.spyOn(api, "rates")
            .mockResolvedValueOnce({ rates: [{ code: "USD", rate: 80 }] })
            .mockRejectedValueOnce(new Error("offline"));
        const { user } = renderUI(<TransferDialog accounts={mixed.accounts} onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Sent (RUB)"), "80");
        expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "1");
        await act(async () => {
            useStore.setState({ snapshot: { ...mixed, rates: [] } });
        });
        expect(screen.getByLabelText("Received (USD)")).toHaveAttribute("placeholder", "");
        expect(screen.getByRole("button", { name: "Transfer" })).toBeDisabled();
        await user.type(screen.getByLabelText("Received (USD)"), "1");
        expect(screen.queryByText(/No exchange rate/)).not.toBeInTheDocument();
    });
});
