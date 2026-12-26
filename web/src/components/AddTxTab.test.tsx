import { useLayoutEffect } from "react";
import { act } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AddTxTab from "./AddTxTab.jsx";
import { atDemo, renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { useStore } from "../store.js";
import type { UserEvent } from "@testing-library/user-event";
import type { Transaction, TransactionCreate } from "../types.js";

const created = (id: number, body: TransactionCreate): Transaction => ({
    id,
    bankCategory: "",
    transferId: null,
    comment: body.comment ?? "",
    description: body.description ?? "",
    categoryId: body.categoryId ?? null,
    ...body,
});

describe("AddTxTab", () => {
    beforeEach(() => {
        resetStore();
        seed();
    });

    const fillAmount = async (user: UserEvent, amount = "12.50") => {
        await user.type(screen.getByLabelText("Amount"), amount);
    };

    it("validates typed dates and uses the shared calendar to choose a day", async () => {
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await fillAmount(user);
        const date = screen.getByLabelText("Date");
        await user.clear(date);
        await user.type(date, "31022025");
        expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
        await user.clear(date);
        await user.type(date, "10032025");
        await user.click(screen.getByRole("button", { name: "Choose Date" }));
        await user.click(await screen.findByRole("button", { name: "20 March 2025" }));
        expect(date).toHaveValue("20.03.2025");
        expect(screen.getByRole("button", { name: "Add" })).toBeEnabled();
    });

    it("renders the fields, preselects the first account, and disables an empty form", () => {
        renderUI(<AddTxTab onClose={vi.fn()} />);
        expect(screen.getByLabelText("Amount")).toBeInTheDocument();
        expect(screen.getByLabelText("Description")).toBeInTheDocument();
        expect(screen.getByLabelText("Date")).toBeInTheDocument();
        expect(screen.getByLabelText("Comment")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /Account.*Card/ })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
    });

    it("keeps Add disabled for zero, empty, and invalid amounts", async () => {
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        const add = screen.getByRole("button", { name: "Add" });
        expect(add).toBeDisabled();
        await fillAmount(user, "0");
        expect(add).toBeDisabled();
        await user.clear(screen.getByLabelText("Amount"));
        await fillAmount(user, "oops");
        expect(add).toBeDisabled();
        await user.clear(screen.getByLabelText("Amount"));
        await fillAmount(user, "10");
        expect(add).not.toBeDisabled();
    });

    it("posts an expense and echoes it back, clearing amount but keeping date and account", async () => {
        const add = vi
            .spyOn(useStore.getState(), "addTransaction")
            .mockImplementation(async (body) => created(99, body));
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await fillAmount(user, "12.50");
        await user.type(screen.getByLabelText("Description"), "Coffee");
        await user.click(screen.getByRole("button", { name: /Transaction currency/ }));
        await user.click(
            await screen.findByRole("option", { name: "USD · US dollar", hidden: true }),
        );
        await user.type(screen.getByLabelText("Card (last 4 digits)"), "0012");
        await user.type(screen.getByLabelText("Comment"), "  latte  ");
        await user.click(screen.getByRole("button", { name: "Add" }));
        await waitFor(() =>
            expect(add).toHaveBeenCalledWith({
                date: add.mock.calls[0]![0].date,
                amount: -1250,
                accountId: 1,
                description: "Coffee",
                categoryId: null,
                currency: "USD",
                card: "*0012",
                comment: "latte",
            }),
        );
        expect(add.mock.calls[0]![0].date).toMatch(/^\d{4}-\d{2}-\d{2}T12:00:00$/);
        expect(await screen.findByText("Added in this session")).toBeInTheDocument();
        expect(screen.getByText("Coffee")).toBeInTheDocument();
        expect(screen.getByText("-12,5 $ *0012")).toBeInTheDocument();
        expect(screen.getByLabelText("Amount")).toHaveValue("");
    });

    it("posts an income as a positive amount when the direction is switched", async () => {
        const add = vi
            .spyOn(useStore.getState(), "addTransaction")
            .mockImplementation(async (body) => created(1, body));
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await user.click(screen.getByText("Income"));
        await fillAmount(user, "100");
        await user.click(screen.getByRole("button", { name: "Add" }));
        await waitFor(() =>
            expect(add).toHaveBeenCalledWith(expect.objectContaining({ amount: 10000 })),
        );
    });

    it("submits the chosen category and account", async () => {
        const add = vi
            .spyOn(useStore.getState(), "addTransaction")
            .mockImplementation(async (body) => created(5, body));
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await fillAmount(user, "30");
        await user.click(screen.getByRole("button", { name: /Category/ }));
        await user.click(await screen.findByRole("option", { name: "Groceries", hidden: true }));
        await user.click(screen.getByRole("button", { name: "Add" }));
        await waitFor(() =>
            expect(add).toHaveBeenCalledWith(expect.objectContaining({ categoryId: 2 })),
        );
    });

    it("clears a chosen category when the direction flips", async () => {
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await user.click(screen.getByRole("button", { name: /Category/ }));
        await user.click(await screen.findByRole("option", { name: "Groceries", hidden: true }));
        expect(screen.getByRole("button", { name: /Category.*Groceries/ })).toBeInTheDocument();
        await user.click(screen.getByText("Income"));
        expect(
            screen.queryByRole("button", { name: /Category.*Groceries/ }),
        ).not.toBeInTheDocument();
    });

    it("adds the row on Enter without clicking Add", async () => {
        const add = vi
            .spyOn(useStore.getState(), "addTransaction")
            .mockImplementation(async (body) => created(7, body));
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Amount"), "5{Enter}");
        await waitFor(() => expect(add).toHaveBeenCalledOnce());
    });

    it("does nothing on Enter while the form is invalid", async () => {
        const add = vi.spyOn(useStore.getState(), "addTransaction");
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Description"), "no amount{Enter}");
        expect(add).not.toHaveBeenCalled();
    });

    it("notifies and keeps the form filled when the store rejects", async () => {
        vi.spyOn(useStore.getState(), "addTransaction").mockRejectedValue(new Error("offline"));
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await fillAmount(user, "12");
        await user.click(screen.getByRole("button", { name: "Add" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({
                    title: "Failed to add the transaction",
                    theme: "danger",
                }),
            ),
        );
        expect(screen.queryByText("Added in this session")).not.toBeInTheDocument();
    });

    it("warns and stays disabled when there is no account to book against", () => {
        seed({ accounts: [] });
        renderUI(<AddTxTab onClose={vi.fn()} />);
        expect(screen.getByText(/Create an account first/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
    });

    it("selects a newly arrived account once the snapshot loads", async () => {
        seed({ accounts: [] });
        renderUI(<AddTxTab onClose={vi.fn()} />);
        expect(screen.queryByRole("button", { name: /Account.*Card/ })).not.toBeInTheDocument();
        seed();
        expect(await screen.findByRole("button", { name: /Account.*Card/ })).toBeInTheDocument();
    });

    it("closes the tab from the header", async () => {
        const close = vi.fn();
        const { user } = renderUI(<AddTxTab onClose={close} />);
        await user.click(screen.getByRole("button", { name: "Close Add transaction" }));
        expect(close).toHaveBeenCalledOnce();
    });

    it("adds a real row to the store snapshot on /demo without touching the network", async () => {
        atDemo();
        const before = useStore.getState().snapshot!.transactions.length;
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await user.type(screen.getByLabelText("Amount"), "42");
        await user.type(screen.getByLabelText("Description"), "Demo spend");
        await user.click(screen.getByRole("button", { name: "Add" }));
        await waitFor(() =>
            expect(useStore.getState().snapshot!.transactions.length).toBe(before + 1),
        );
        expect(await screen.findByText("Demo spend")).toBeInTheDocument();
    });
    it("records a currency override and labels the new row in that currency", async () => {
        const add = vi
            .spyOn(useStore.getState(), "addTransaction")
            .mockImplementation(async (body) => created(99, body));
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await user.click(screen.getByRole("button", { name: /Transaction currency/ }));
        await user.click(
            await screen.findByRole("option", { name: "USD · US dollar", hidden: true }),
        );
        await fillAmount(user, "10");
        await user.click(screen.getByRole("button", { name: "Add" }));
        await waitFor(() =>
            expect(add).toHaveBeenCalledWith(
                expect.objectContaining({
                    amount: -1000,
                    currency: "USD",
                    accountId: 1,
                }),
            ),
        );
        expect(screen.getByText("-10 $")).toBeInTheDocument();
    });
    it("keeps the chosen currency when the snapshot reloads", async () => {
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await user.click(screen.getByRole("button", { name: /Transaction currency/ }));
        await user.click(
            await screen.findByRole("option", { name: "USD · US dollar", hidden: true }),
        );
        await act(async () => {
            seed();
        });
        await waitFor(() =>
            expect(screen.getByRole("button", { name: /Transaction currency/ })).toHaveTextContent(
                "USD",
            ),
        );
    });
    it("defaults to each selected foreign account's currency", async () => {
        seed({
            accounts: [
                { id: 1, name: "Dollars", currency: "USD" },
                { id: 2, name: "Euros", currency: "EUR" },
            ],
        });
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        expect(screen.getByRole("button", { name: /Transaction currency/ })).toHaveTextContent(
            "USD",
        );
        await user.click(screen.getByRole("button", { name: /Account.*Dollars/ }));
        await user.click(await screen.findByRole("option", { name: "Euros", hidden: true }));
        expect(screen.getByRole("button", { name: /Transaction currency/ })).toHaveTextContent(
            "EUR",
        );
        await user.click(screen.getByRole("button", { name: /Transaction currency/ }));
        await user.click(
            await screen.findByRole("option", { name: "GBP · Pound sterling", hidden: true }),
        );
        await user.type(screen.getByLabelText("Card (last 4 digits)"), "1234");
        await user.click(screen.getByRole("button", { name: /Account.*Euros/ }));
        await user.click(await screen.findByRole("option", { name: "Dollars", hidden: true }));
        expect(screen.getByLabelText("Card (last 4 digits)")).toHaveValue("");
        expect(screen.getByRole("button", { name: /Transaction currency/ })).toHaveTextContent(
            "USD",
        );
    });
    it("shows the account currency on the first paint", () => {
        seed({ accounts: [{ id: 1, name: "Dollars", currency: "USD" }] });
        let firstCurrency: string | null = null;
        function FirstPaint() {
            useLayoutEffect(() => {
                firstCurrency = screen.getByRole("button", {
                    name: /Transaction currency/,
                }).textContent;
            }, []);
            return <AddTxTab onClose={vi.fn()} />;
        }
        renderUI(<FirstPaint />);
        expect(firstCurrency).toContain("USD");
    });

    it("retains the entered denomination while no account is available", async () => {
        const { user } = renderUI(<AddTxTab onClose={vi.fn()} />);
        await user.click(screen.getByRole("button", { name: /Transaction currency/ }));
        await user.click(await screen.findByRole("option", { name: "EUR · Euro", hidden: true }));
        await fillAmount(user);
        await act(async () => {
            seed({ accounts: [] });
        });
        expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
        expect(screen.getByRole("button", { name: /Transaction currency/ })).toHaveTextContent(
            "EUR",
        );
        expect(screen.getByText(/Create an account first/)).toBeInTheDocument();
    });
});
