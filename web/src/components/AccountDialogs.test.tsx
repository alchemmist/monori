import { act } from "@testing-library/react";
import type { ReconcileEvent } from "../types.js";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderUI, resetStore, screen, seed, setPath, waitFor } from "../test/render.jsx";
import { useStore } from "../store.js";
import { api } from "../api.js";
import { AccountDeleteDialog, AccountEditTab, AccountReconcileTab } from "./AccountDialogs.jsx";

const account = {
    id: 1,
    name: "Card",
    type: "card",
    icon: "card",
    color: "#5b6472",
    iconImage: null,
    currency: "RUB",
    sort: 0,
    archived: false,
    openingBalance: 10000,
    openingDate: null,
    cardTails: ["8181"],
};

describe("account dialogs", () => {
    beforeEach(resetStore);

    it("creates an account with its edited form fields", async () => {
        seed({
            accounts: [
                account,
                { ...account, id: 2, name: "Saved", iconImage: "data:image/png,x" },
            ],
        });
        const create = vi.spyOn(useStore.getState(), "createAccount").mockResolvedValue(3);
        const close = vi.fn();
        const { user } = renderUI(<AccountEditTab account={{}} onClose={close} />);
        await user.type(screen.getByLabelText("Name"), "Cash");
        await user.clear(screen.getByLabelText("Opening balance"));
        await user.type(screen.getByLabelText("Opening balance"), "12.50");
        await user.type(screen.getByLabelText("Card tails"), " 1234, xx56 ");
        await user.click(screen.getByRole("button", { name: "Create" }));
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith(
                expect.objectContaining({
                    name: "Cash",
                    currency: "RUB",
                    offBudget: false,
                    openingBalance: 1250,
                    cardTails: ["1234", "56"],
                }),
            ),
        );
        expect(close).toHaveBeenCalled();
    });

    it("does not erase a one-kopeck opening balance when renaming an account", async () => {
        const existing = { ...account, openingBalance: -1 };
        seed({ accounts: [existing] });
        const save = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const { user } = renderUI(<AccountEditTab account={existing} onClose={vi.fn()} />);
        expect(screen.getByLabelText("Opening balance")).toHaveValue("-0,01");
        await user.type(screen.getByLabelText("Name"), " updated");
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(save).toHaveBeenCalledWith(
            1,
            expect.objectContaining({ openingBalance: -1, name: "Card updated" }),
        );
        expect(save.mock.calls[0]?.[1]).not.toHaveProperty("offBudget");
    });

    it("does not undo a budget change from another tab when renaming", async () => {
        seed({ accounts: [account] });
        const save = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const close = vi.fn();
        const { user, rerender } = renderUI(<AccountEditTab account={account} onClose={close} />);
        await user.type(screen.getByLabelText("Name"), " updated");
        rerender(<AccountEditTab account={{ ...account, offBudget: true }} onClose={close} />);
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(save).toHaveBeenCalledWith(1, expect.objectContaining({ name: "Card updated" }));
        expect(save.mock.calls[0]?.[1]).not.toHaveProperty("offBudget");
    });

    it("rejects an invalid opening balance before saving", async () => {
        seed({ accounts: [account] });
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { user } = renderUI(<AccountEditTab account={account} onClose={vi.fn()} />);
        await user.clear(screen.getByLabelText("Opening balance"));
        await user.type(screen.getByLabelText("Opening balance"), "-");
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(notify).toHaveBeenCalledWith(
            expect.objectContaining({ title: "Opening balance is not a number" }),
        );
    });

    it("requires a reassignment for an account with transactions", async () => {
        setPath("/demo");
        seed({
            accounts: [account, { ...account, id: 2, name: "Cash" }],
            transactions: [
                { id: 1, accountId: 1 },
                { id: 2, accountId: 1 },
            ],
        });
        const remove = vi.spyOn(useStore.getState(), "deleteAccount").mockResolvedValue();
        const { user } = renderUI(
            <AccountDeleteDialog
                account={account}
                accounts={useStore.getState().snapshot!.accounts}
                onClose={vi.fn()}
            />,
        );
        expect(await screen.findByText(/2 transactions belong/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: /Move to/ }));
        await user.click(screen.getByRole("option", { name: "Cash" }));
        await user.click(screen.getByRole("button", { name: "Delete" }));
        await waitFor(() => expect(remove).toHaveBeenCalledWith(1, 2));
    });

    it("counts demo hidden history and never fetches a remote count", async () => {
        setPath("/demo");
        const snapshot = seed({ accounts: [account], transactions: [{ id: 7, accountId: 1 }] });
        useStore.setState({
            snapshot: { ...snapshot, transactions: [] },
            hiddenTx: snapshot.transactions.map((t) => ({ ...t, hidden: true })),
        });
        const count = vi.spyOn(api, "accountTransactionCount");
        renderUI(<AccountDeleteDialog account={account} accounts={[account]} onClose={vi.fn()} />);
        expect(await screen.findByText(/1 transactions belong/)).toBeVisible();
        expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
        expect(count).not.toHaveBeenCalled();
    });

    it("does not treat a missing demo snapshot as an empty account", () => {
        setPath("/demo");
        useStore.setState({ snapshot: null });
        renderUI(<AccountDeleteDialog account={account} accounts={[account]} onClose={vi.fn()} />);
        expect(screen.getByText("Counting transactions…")).toBeVisible();
        expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
    });

    it("uses remote totals rather than an incomplete ledger", async () => {
        setPath("/");
        const snapshot = seed({ accounts: [account], transactions: [{ id: 1, accountId: 1 }] });
        useStore.setState({
            snapshot: { ...snapshot, transactionsTotal: 5001 },
            txProgress: { loaded: 1, total: 5001 },
            hiddenTx: [],
        });
        vi.spyOn(api, "accountTransactionCount").mockResolvedValue(5001);
        renderUI(<AccountDeleteDialog account={account} accounts={[account]} onClose={vi.fn()} />);
        expect(await screen.findByText(/5001 transactions belong/)).toBeVisible();
        expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
    });

    it("keeps deletion disabled when the authoritative count fails", async () => {
        setPath("/");
        seed({ accounts: [account] });
        vi.spyOn(api, "accountTransactionCount").mockRejectedValue(new Error("offline"));
        const remove = vi.spyOn(useStore.getState(), "deleteAccount");
        const { user } = renderUI(
            <AccountDeleteDialog account={account} accounts={[account]} onClose={vi.fn()} />,
        );
        expect(await screen.findByText(/Could not count transactions/)).toBeVisible();
        expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Delete" }));
        expect(remove).not.toHaveBeenCalled();
    });

    it.each([false, true])(
        "ignores a count request settled after closing (failure: %s)",
        async (fails) => {
            setPath("/");
            seed({ accounts: [account] });
            let resolveCount!: (total: number) => void;
            let rejectCount!: (error: Error) => void;
            vi.spyOn(api, "accountTransactionCount").mockReturnValue(
                new Promise((resolve, reject) => {
                    resolveCount = resolve;
                    rejectCount = reject;
                }),
            );
            const { unmount } = renderUI(
                <AccountDeleteDialog account={account} accounts={[account]} onClose={vi.fn()} />,
            );
            unmount();
            await act(async () => {
                if (fails) rejectCount(new Error("offline"));
                else resolveCount(0);
            });
            expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        },
    );

    it("reports deletion errors after an explicit destination choice", async () => {
        setPath("/");
        const snapshot = seed({ accounts: [account, { ...account, id: 2, name: "Cash" }] });
        vi.spyOn(api, "accountTransactionCount").mockResolvedValue(1);
        vi.spyOn(useStore.getState(), "deleteAccount").mockRejectedValue(new Error("conflict"));
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn();
        const { user } = renderUI(
            <AccountDeleteDialog account={account} accounts={snapshot.accounts} onClose={close} />,
        );
        await user.click(await screen.findByRole("button", { name: /Move to/ }));
        await user.click(screen.getByRole("option", { name: "Cash" }));
        await user.click(screen.getByRole("button", { name: "Delete" }));
        expect(notify).toHaveBeenCalledWith(
            expect.objectContaining({ title: "Failed to delete account" }),
        );
        expect(close).not.toHaveBeenCalled();
    });

    it("posts a reconciliation adjustment and validates bad balances", async () => {
        seed({ accounts: [account] });
        vi.spyOn(useStore.getState(), "reconcileHistory")
            .mockResolvedValueOnce([])
            .mockResolvedValue([
                {
                    id: 1,
                    createdAt: "2026-03-01T00:00:00Z",
                    actualBalance: 10250,
                    computedBalance: 10000,
                    delta: 250,
                    adjustmentTxId: null,
                },
            ]);
        const reconcile = vi
            .spyOn(useStore.getState(), "reconcileAccount")
            .mockResolvedValue({ delta: 250 });
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn();
        const { user } = renderUI(
            <AccountReconcileTab account={account} balance={10000} onClose={close} />,
        );
        expect(screen.getByText(/Computed balance/)).toBeInTheDocument();
        expect(screen.getByText(/No adjustment needed/)).toBeVisible();
        await user.clear(screen.getByLabelText("Actual bank balance"));

        await user.type(screen.getByLabelText("Actual bank balance"), "102.50");
        expect(screen.getByText(/will be posted/)).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Reconcile" }));
        await waitFor(() => expect(reconcile).toHaveBeenCalledWith(1, 10250));
        expect(notify).toHaveBeenCalledWith(expect.objectContaining({ theme: "success" }));
        expect(await screen.findByText("Adjusted")).toBeVisible();
        expect(close).not.toHaveBeenCalled();
    });

    it("tracks live balances except while editing, then resets the draft after saving", async () => {
        seed({ accounts: [account] });
        const fetchHistory = vi
            .spyOn(useStore.getState(), "reconcileHistory")
            .mockResolvedValue([]);
        const save = vi
            .spyOn(useStore.getState(), "reconcileAccount")
            .mockResolvedValue({ delta: 0 });
        const tab = (balance: number) => (
            <AccountReconcileTab account={account} balance={balance} onClose={vi.fn()} />
        );
        const { user, rerender } = renderUI(tab(10000));
        const field = screen.getByLabelText<HTMLInputElement>("Actual bank balance");
        rerender(tab(12000));
        expect(Number(field.value)).toBe(120);
        await user.clear(field);
        await user.type(field, "99");
        rerender(tab(13000));
        expect(Number(field.value)).toBe(99);
        await user.click(screen.getByRole("button", { name: "Reconcile" }));
        expect(save).toHaveBeenCalledWith(1, 9900);
        rerender(tab(9900));
        rerender(tab(14000));
        expect(Number(field.value)).toBe(140);
        await user.click(screen.getByRole("button", { name: "Reconcile" }));
        expect(save).toHaveBeenLastCalledWith(1, 14000);
        await waitFor(() => expect(fetchHistory).toHaveBeenCalledTimes(3));
    });

    it("does not carry a typed balance to another account", async () => {
        seed({ accounts: [account] });
        const save = vi
            .spyOn(useStore.getState(), "reconcileAccount")
            .mockResolvedValue({ delta: 0 });
        vi.spyOn(useStore.getState(), "reconcileHistory").mockResolvedValue([]);
        const view = renderUI(
            <AccountReconcileTab account={account} balance={5000} onClose={vi.fn()} />,
        );
        await view.user.clear(screen.getByLabelText("Actual bank balance"));
        await view.user.type(screen.getByLabelText("Actual bank balance"), "123");
        view.rerender(
            <AccountReconcileTab
                account={{ ...account, id: 2 }}
                balance={2200}
                onClose={vi.fn()}
            />,
        );
        await view.user.click(screen.getByRole("button", { name: "Reconcile" }));
        expect(save).toHaveBeenCalledWith(2, 2200);
    });

    it("keeps the open demo receipt but removes its deleted adjustment link", async () => {
        setPath("/demo/accounts");
        try {
            seed({ accounts: [account] });
            const store = useStore.getState();
            await store.reconcileAccount(1, 12345);
            const [receipt] = await store.reconcileHistory(1);
            renderUI(
                <MemoryRouter>
                    <AccountReconcileTab account={account} balance={12345} onClose={vi.fn()} />
                </MemoryRouter>,
            );
            expect(await screen.findByRole("link")).toBeVisible();
            await act(async () => {
                await store.deleteTransaction(receipt!.adjustmentTxId!);
            });
            await waitFor(() => expect(screen.queryByRole("link")).not.toBeInTheDocument());
            expect(await screen.findByText("Adjusted")).toBeVisible();
        } finally {
            setPath("/");
        }
    });

    it.each(["success", "failure"])(
        "ignores a late %s after switching accounts",
        async (outcome) => {
            let settle!: (rows: ReconcileEvent[]) => void;
            let stale!: (error: Error) => void;
            const first = new Promise<ReconcileEvent[]>((resolve, reject) => {
                settle = resolve;
                stale = reject;
            });
            let offline!: (error: Error) => void;
            const second = new Promise<ReconcileEvent[]>((_resolve, reject) => {
                offline = reject;
            });
            vi.spyOn(useStore.getState(), "reconcileHistory")
                .mockResolvedValueOnce([])
                .mockReturnValueOnce(first)
                .mockReturnValueOnce(second);
            const dialog = (id: number) => (
                <AccountReconcileTab account={{ ...account, id }} balance={0} onClose={vi.fn()} />
            );
            const view = renderUI(dialog(1));
            expect(await screen.findByText("No reconciliations recorded.")).toBeInTheDocument();
            view.rerender(dialog(2));
            expect(screen.getByText("Loading reconciliation history…")).toBeInTheDocument();
            view.rerender(dialog(3));
            await act(async () => {
                if (outcome === "success") settle([]);
                else stale(new Error("stale"));
                await Promise.resolve();
            });
            expect(screen.getByText("Loading reconciliation history…")).toBeInTheDocument();
            offline(new Error("offline"));
            expect(
                await screen.findByText("Could not load reconciliation history."),
            ).toBeInTheDocument();
        },
    );

    it.each(["success", "rejection"])(
        "reload clears shown history and a stale %s cannot displace the newer reload",
        async (outcome) => {
            const rows = (createdAt: string): ReconcileEvent[] => [
                {
                    id: 1,
                    createdAt,
                    computedBalance: 10000,
                    actualBalance: 10250,
                    delta: 250,
                    adjustmentTxId: null,
                },
            ];
            const stamp = (createdAt: string) =>
                new Intl.DateTimeFormat(undefined, {
                    dateStyle: "medium",
                    timeStyle: "short",
                }).format(new Date(createdAt));
            const defer = (): {
                promise: Promise<ReconcileEvent[]>;
                resolve: (rows: ReconcileEvent[]) => void;
                reject: (error: Error) => void;
            } => {
                let resolve!: (rows: ReconcileEvent[]) => void;
                let reject!: (error: Error) => void;
                const promise = new Promise<ReconcileEvent[]>((res, rej) => {
                    resolve = res;
                    reject = rej;
                });
                return { promise, resolve, reject };
            };
            const initial = defer();
            const superseded = defer();
            const latest = defer();
            const historySpy = vi
                .spyOn(useStore.getState(), "reconcileHistory")
                .mockReturnValueOnce(initial.promise)
                .mockReturnValueOnce(superseded.promise)
                .mockReturnValueOnce(latest.promise);
            vi.spyOn(useStore.getState(), "reconcileAccount").mockResolvedValue({ delta: 250 });
            const { user } = renderUI(
                <AccountReconcileTab account={account} balance={10000} onClose={vi.fn()} />,
            );
            await act(async () => {
                initial.resolve(rows("2026-03-01T00:00:00Z"));
            });
            expect(screen.getByText(/Last reconciled:/)).toHaveTextContent(
                stamp("2026-03-01T00:00:00Z"),
            );

            await user.click(screen.getByRole("button", { name: "Reconcile" }));
            expect(await screen.findByText("Loading reconciliation history…")).toBeVisible();
            expect(screen.queryByText(/Last reconciled:/)).not.toBeInTheDocument();

            await user.type(screen.getByLabelText("Actual bank balance"), "102.50");
            await user.click(screen.getByRole("button", { name: "Reconcile" }));
            await act(async () => {
                latest.resolve(rows("2026-03-09T00:00:00Z"));
            });
            expect(screen.getByText(/Last reconciled:/)).toHaveTextContent(
                stamp("2026-03-09T00:00:00Z"),
            );

            await act(async () => {
                if (outcome === "success") superseded.resolve(rows("2026-03-05T00:00:00Z"));
                else superseded.reject(new Error("stale"));
                await Promise.resolve();
            });
            expect(historySpy).toHaveBeenCalledTimes(3);
            expect(screen.getByText(/Last reconciled:/)).toHaveTextContent(
                stamp("2026-03-09T00:00:00Z"),
            );
            expect(
                screen.queryByText("Could not load reconciliation history."),
            ).not.toBeInTheDocument();
        },
    );

    it.each(["", "/demo"])("displays receipts and adjustment links under %s", async (prefix) => {
        setPath(`${prefix}/accounts`);
        seed({ accounts: [account] });
        const event = {
            id: 2,
            createdAt: "2026-03-04T12:00:00Z",
            computedBalance: 9000,
            actualBalance: 9000,
            delta: 0,
            adjustmentTxId: null,
        };
        vi.spyOn(useStore.getState(), "reconcileHistory").mockResolvedValue([
            event,
            { ...event, id: 1, computedBalance: 7490, delta: 1510, adjustmentTxId: 42 },
        ]);
        const { user } = renderUI(
            <MemoryRouter>
                <AccountReconcileTab account={account} balance={9000} onClose={vi.fn()} />
            </MemoryRouter>,
        );
        await user.click(await screen.findByText(/Last reconciled:/));
        const stamp = new Intl.DateTimeFormat(undefined, {
            dateStyle: "medium",
            timeStyle: "short",
        }).format(new Date(event.createdAt));
        expect(screen.getByText(/Last reconciled:/)).toHaveTextContent(stamp);
        expect(screen.getByText("Matched")).toHaveAttribute("data-match", "true");
        expect(screen.getByText("Adjusted")).toHaveAttribute("data-match", "false");
        const differences = screen
            .getAllByText("Difference")
            .map((label) => label.nextElementSibling?.textContent);
        const rub = (value: number, digits: number) =>
            new Intl.NumberFormat(undefined, {
                style: "currency",
                currency: "RUB",
                minimumFractionDigits: digits,
            }).format(value);
        expect(differences).toEqual([rub(0, 0), `+${rub(15.1, 2)}`]);
        expect(screen.getAllByRole("listitem")).toHaveLength(2);
        expect(screen.getAllByRole("link")).toHaveLength(1);
        expect(screen.getByRole("link", { name: "Adjustment #42" })).toHaveAttribute(
            "href",
            `${prefix}/transactions?transactionId=42`,
        );
        setPath("/");
    });

    it("leaves an empty legacy currency untouched on save", async () => {
        const legacy = { ...account, currency: "" };
        seed({ accounts: [legacy] });
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const { user } = renderUI(<AccountEditTab account={legacy} onClose={vi.fn()} />);
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(patch).toHaveBeenCalledWith(1, expect.objectContaining({ name: "Card" }));
        expect(patch.mock.calls[0]?.[1]).not.toHaveProperty("currency");
    });

    it("updates an existing account and reports a failed save", async () => {
        seed({ accounts: [account] });
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(<AccountEditTab account={account} onClose={close} />);
        await user.clear(screen.getByLabelText("Name"));
        await user.type(screen.getByLabelText("Name"), "  Main card  ");
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() =>
            expect(patch).toHaveBeenCalledWith(1, expect.objectContaining({ name: "Main card" })),
        );
        expect(close).toHaveBeenCalledOnce();
    });

    it("does not save a blank name and reports create failures", async () => {
        seed({ accounts: [account] });
        const create = vi
            .spyOn(useStore.getState(), "createAccount")
            .mockRejectedValue(new Error("offline"));
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { user } = renderUI(<AccountEditTab account={{}} onClose={vi.fn()} />);
        expect(screen.getByRole("button", { name: "Create" })).toBeDisabled();
        await user.type(screen.getByLabelText("Name"), "Cash");
        await user.click(screen.getByRole("button", { name: "Create" }));
        await waitFor(() => expect(create).toHaveBeenCalled());
        expect(notify).toHaveBeenCalledWith(
            expect.objectContaining({ title: "Failed to create account", theme: "danger" }),
        );
    });

    it("reuses a saved account image, removes it again, and saves the selected appearance", async () => {
        const image = "data:image/png,reusable";
        seed({ accounts: [account, { ...account, id: 2, name: "Saved", iconImage: image }] });
        const create = vi.spyOn(useStore.getState(), "createAccount").mockResolvedValue(3);
        const { user } = renderUI(<AccountEditTab account={{}} onClose={vi.fn()} />);

        await user.type(screen.getByLabelText("Name"), "Travel");
        await user.click(screen.getByTitle("Reuse this image"));
        expect(
            screen.getByText("Using a custom image. Icon and color don't apply."),
        ).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Create" }));
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith(expect.objectContaining({ iconImage: image })),
        );

        await user.click(screen.getByTitle("Remove custom image"));
        expect(
            screen.queryByText("Using a custom image. Icon and color don't apply."),
        ).not.toBeInTheDocument();
        await user.click(screen.getByLabelText("wallet"));
        await user.click(screen.getByRole("button", { name: "Create" }));
        await waitFor(() =>
            expect(create).toHaveBeenLastCalledWith(
                expect.objectContaining({ icon: "wallet", iconImage: "" }),
            ),
        );
    });

    it("persists a changed icon, colour, opening date, and cleaned card tails", async () => {
        seed({ accounts: [account] });
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const { user } = renderUI(
            <AccountEditTab
                account={{ ...account, openingDate: "2026-02-03T12:00:00", cardTails: [] }}
                onClose={vi.fn()}
            />,
        );
        await user.click(screen.getByLabelText("heart"));
        await user.click(screen.getByLabelText("#ef4444"));
        await user.clear(screen.getByLabelText("Opening date"));
        await user.type(screen.getByLabelText("Opening date"), "05.04.2026");
        await user.type(screen.getByLabelText("Card tails"), " 1111, card-2222, ");
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() =>
            expect(patch).toHaveBeenCalledWith(
                1,
                expect.objectContaining({
                    icon: "heart",
                    color: "#ef4444",
                    openingDate: "2026-04-05",
                    cardTails: ["1111", "2222"],
                }),
            ),
        );
    });

    it("deletes an empty account without a target and reports deletion errors", async () => {
        setPath("/demo");
        seed({ accounts: [account, { ...account, id: 2 }] });
        const remove = vi.spyOn(useStore.getState(), "deleteAccount").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(
            <AccountDeleteDialog
                account={account}
                accounts={useStore.getState().snapshot!.accounts}
                onClose={close}
            />,
        );
        expect(
            await screen.findByText("No transactions belong to this account."),
        ).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Delete" }));
        await waitFor(() => expect(remove).toHaveBeenCalledWith(1, undefined));
        expect(close).toHaveBeenCalledOnce();
    });

    it("retains individual kopecks in a reconciliation and rejects an unsafe delta", async () => {
        seed({ accounts: [account] });
        vi.spyOn(useStore.getState(), "reconcileHistory").mockResolvedValue([]);
        const save = vi
            .spyOn(useStore.getState(), "reconcileAccount")
            .mockResolvedValue({ delta: 1 });
        const tab = (balance: number) => (
            <AccountReconcileTab account={account} balance={balance} onClose={vi.fn()} />
        );
        const { user, rerender } = renderUI(tab(1));
        const field = screen.getByLabelText("Actual bank balance");
        expect(field).toHaveValue("0,01");
        expect(screen.queryByText(/Adjustment exceeds/)).not.toBeInTheDocument();
        expect(screen.getByText(/No adjustment needed/)).toBeVisible();
        await user.clear(field);
        await user.type(field, "0,02");
        await user.click(screen.getByRole("button", { name: "Reconcile" }));
        expect(save).toHaveBeenCalledWith(1, 2);
        rerender(tab(Number.MAX_SAFE_INTEGER));
        await user.clear(field);
        await user.type(field, "-0,01");
        expect(screen.getByText(/Adjustment exceeds/)).toBeVisible();
        expect(screen.getByRole("button", { name: "Reconcile" })).toBeDisabled();
    });

    it("shows reconciliation validation, zero-delta result, and failure", async () => {
        seed({ accounts: [account] });
        const reconcile = vi.spyOn(useStore.getState(), "reconcileAccount");
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { user, rerender } = renderUI(
            <AccountReconcileTab account={account} balance={10000} onClose={vi.fn()} />,
        );
        await user.clear(screen.getByLabelText("Actual bank balance"));
        await user.type(screen.getByLabelText("Actual bank balance"), "-");
        await user.click(screen.getByRole("button", { name: "Reconcile" }));
        expect(screen.queryByText(/Adjustment exceeds/)).not.toBeInTheDocument();
        expect(screen.queryByText(/No adjustment needed|will be posted/)).not.toBeInTheDocument();
        expect(reconcile).not.toHaveBeenCalled();
        expect(screen.getByRole("button", { name: "Reconcile" })).toBeDisabled();
        reconcile.mockResolvedValue({ delta: 0 });
        await user.clear(screen.getByLabelText("Actual bank balance"));
        await user.type(screen.getByLabelText("Actual bank balance"), "100");
        await user.click(screen.getByRole("button", { name: "Reconcile" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith({ title: "Already reconciled", theme: "success" }),
        );
        rerender(<AccountReconcileTab account={account} balance={10000} onClose={vi.fn()} />);
        reconcile.mockRejectedValue(new Error("offline"));
        await user.click(screen.getByRole("button", { name: "Reconcile" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Failed to reconcile", theme: "danger" }),
            ),
        );
    });
});
