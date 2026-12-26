import { beforeEach, expect, it, vi } from "vitest";
import { renderUI, resetStore, screen, seed, tx, waitFor } from "../test/render.jsx";
import { api } from "../api.js";
import { buildSnapshot, setPath } from "../test/render.js";
import { useStore } from "../store.js";
import ConvertTransferDialog from "./ConvertTransferDialog.jsx";

beforeEach(resetStore);

it.each([15000000, -15000000])(
    "converts %i using the selected opposite account",
    async (amount) => {
        const snapshot = seed({
            accounts: [
                { id: 2, name: "Bank B" },
                { id: 1, name: "Bank A" },
                { id: 3, name: "Old", archived: true },
            ],
        });
        const convert = vi
            .spyOn(useStore.getState(), "convertToTransfer")
            .mockResolvedValue({ transferId: "transfer", refreshError: null });
        const close = vi.fn();
        const { user } = renderUI(
            <ConvertTransferDialog
                transaction={tx(10, { amount, accountId: 1, currency: "EUR" })}
                accounts={snapshot.accounts}
                onClose={close}
            />,
        );
        expect(screen.getByText(/150\s000 €/)).toBeInTheDocument();
        expect(screen.getByText(`${amount > 0 ? "To" : "From"}: Bank A`)).toBeInTheDocument();
        expect(screen.getByText(/A matching/)).toHaveTextContent(amount > 0 ? "outflow" : "inflow");
        expect(screen.getByRole("button", { name: "Create transfer" })).toBeDisabled();
        await user.click(
            screen.getByRole("button", {
                name: new RegExp(`${amount > 0 ? "From" : "To"} account`),
            }),
        );
        expect(
            screen.queryByRole("option", { name: "Bank A", hidden: true }),
        ).not.toBeInTheDocument();
        expect(screen.queryByRole("option", { name: "Old", hidden: true })).not.toBeInTheDocument();
        await user.click(await screen.findByRole("option", { name: "Bank B", hidden: true }));
        expect(screen.getByRole("button", { name: /account.*Bank B/ })).toBeInTheDocument();
        expect(screen.queryByText("Choose an account")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Create transfer" }));
        await waitFor(() => expect(close).toHaveBeenCalledOnce());
        expect(convert).toHaveBeenCalledExactlyOnceWith(10, 2, undefined);
        expect(useStore.getState().toast?.title).toBe("Transfer created");
    },
);

it("explains when no opposite account exists and can be cancelled", async () => {
    const snapshot = seed({ accounts: [{ id: 1, name: "Bank A" }] });
    const close = vi.fn();
    const { user } = renderUI(
        <ConvertTransferDialog
            transaction={tx(1, { accountId: 1 })}
            accounts={snapshot.accounts}
            onClose={close}
        />,
    );
    expect(
        screen.getByText("Add another active account to create a transfer."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create transfer" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(close).toHaveBeenCalledOnce();
});

it("prevents duplicate submissions while pending and keeps failures open", async () => {
    const snapshot = seed({
        accounts: [
            { id: 1, name: "Bank A" },
            { id: 2, name: "Bank B" },
        ],
    });
    let reject!: (error: Error) => void;
    const convert = vi.spyOn(useStore.getState(), "convertToTransfer").mockReturnValue(
        new Promise((_, no) => {
            reject = no;
        }),
    );
    const close = vi.fn();
    const { user } = renderUI(
        <ConvertTransferDialog
            transaction={tx(1, { amount: 100, accountId: 1 })}
            accounts={snapshot.accounts}
            onClose={close}
        />,
    );
    await user.click(screen.getByRole("button", { name: /From account/ }));
    await user.click(await screen.findByRole("option", { name: "Bank B", hidden: true }));
    const submit = screen.getByRole("button", { name: "Create transfer" });
    await user.click(submit);
    expect(submit).toBeDisabled();
    await user.click(submit);
    expect(convert).toHaveBeenCalledOnce();
    reject(new Error("offline"));
    await waitFor(() =>
        expect(useStore.getState().toast).toEqual({
            title: "Failed to create transfer",
            theme: "danger",
            content: "Error: offline",
        }),
    );
    expect(close).not.toHaveBeenCalled();
    expect(submit).toBeEnabled();
});

it("handles an account removed while the conversion dialog is open", () => {
    renderUI(
        <ConvertTransferDialog
            transaction={tx(1, { accountId: 99 })}
            accounts={[]}
            onClose={vi.fn()}
        />,
    );
    expect(
        screen.getByText("Add another active account to create a transfer."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create transfer" })).toBeDisabled();
});

it("offers read-only refresh retries after the transfer was committed", async () => {
    setPath("/transactions");
    const original = tx(1, { amount: 100, accountId: 1 });
    const before = seed({
        accounts: [
            { id: 1, name: "Bank A" },
            { id: 2, name: "Bank B" },
        ],
        transactions: [original],
    });
    const after = buildSnapshot({
        accounts: before.accounts,
        transactions: [
            { ...original, transferId: "committed" },
            tx(2, { amount: -100, accountId: 2, transferId: "committed" }),
        ],
    });
    const create = vi
        .spyOn(api, "convertToTransfer")
        .mockResolvedValue({ transferId: "committed" });
    let failRefresh!: (error: Error) => void;
    const read = vi
        .spyOn(api, "snapshot")
        .mockRejectedValueOnce(new Error("refresh offline"))
        .mockImplementationOnce(
            () =>
                new Promise((_, reject) => {
                    failRefresh = reject;
                }),
        )
        .mockResolvedValue(after);
    const close = vi.fn();
    const { user, rerender } = renderUI(
        <ConvertTransferDialog transaction={original} accounts={before.accounts} onClose={close} />,
    );
    expect(screen.getByRole("dialog", { name: "Convert to transfer" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /From account/ }));
    await user.click(await screen.findByRole("option", { name: "Bank B", hidden: true }));
    await user.click(screen.getByRole("button", { name: "Create transfer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Transfer created");
    expect(screen.getByRole("alert")).toHaveTextContent("refresh offline");
    expect(useStore.getState().toast).toEqual({
        title: "Transfer created, but refresh failed",
        theme: "warning",
        content: "Error: refresh offline",
    });
    expect(screen.queryByRole("button", { name: "Create transfer" })).not.toBeInTheDocument();
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Transfer created" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /From account/ })).not.toBeInTheDocument();
    rerender(<ConvertTransferDialog transaction={original} accounts={[]} onClose={close} />);
    const retry = screen.getByRole("button", { name: "Retry refresh" });
    await user.click(retry);
    expect(retry).toBeDisabled();
    await user.click(retry);
    expect(read).toHaveBeenCalledTimes(2);
    failRefresh(new Error("still offline"));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("still offline"));
    expect(close).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Retry refresh" }));
    await waitFor(() => expect(close).toHaveBeenCalledOnce());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(create).toHaveBeenCalledExactlyOnceWith(1, 2, undefined);
    expect(read).toHaveBeenCalledTimes(3);
    expect(useStore.getState().toast).toEqual({
        title: "Transactions refreshed",
        theme: "success",
    });
    expect(useStore.getState().snapshot?.transactions).toEqual(after.transactions);
});

it.each(["create-success", "create-failure", "retry-success", "retry-failure"])(
    "ignores completion of a dismissed dialog (%s)",
    async (phase) => {
        const snapshot = seed({
            accounts: [
                { id: 1, name: "Bank A" },
                { id: 2, name: "Bank B" },
            ],
        });
        let settle!: () => void;
        const convert = vi.spyOn(useStore.getState(), "convertToTransfer");
        if (phase.startsWith("create")) {
            convert.mockReturnValue(
                new Promise((resolve, reject) => {
                    settle = () =>
                        phase.endsWith("failure")
                            ? reject(new Error("late failure"))
                            : resolve({ transferId: "created", refreshError: null });
                }),
            );
        } else {
            convert.mockResolvedValue({ transferId: "created", refreshError: "offline" });
            vi.spyOn(useStore.getState(), "load").mockReturnValue(
                new Promise((resolve) => {
                    settle = () => resolve(phase.endsWith("failure") ? "still offline" : null);
                }),
            );
        }
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn(() => unmount());
        const first = renderUI(
            <ConvertTransferDialog
                transaction={tx(1, { amount: 100, accountId: 1 })}
                accounts={snapshot.accounts}
                onClose={close}
            />,
        );
        const unmount = first.unmount;
        await first.user.click(screen.getByRole("button", { name: /From account/ }));
        await first.user.click(await screen.findByRole("option", { name: "Bank B", hidden: true }));
        await first.user.click(screen.getByRole("button", { name: "Create transfer" }));
        if (phase.startsWith("retry"))
            await first.user.click(await screen.findByRole("button", { name: "Retry refresh" }));
        await first.user.click(
            screen.getByRole("button", { name: phase.startsWith("retry") ? "Close" : "Cancel" }),
        );
        expect(close).toHaveBeenCalledOnce();
        const nextClose = vi.fn();
        renderUI(
            <ConvertTransferDialog
                transaction={tx(2, { amount: 200, accountId: 1 })}
                accounts={snapshot.accounts}
                onClose={nextClose}
            />,
        );
        notify.mockClear();
        settle();
        await new Promise((resolve) => setTimeout(resolve, 0));
        expect(close).toHaveBeenCalledOnce();
        expect(nextClose).not.toHaveBeenCalled();
        expect(notify).not.toHaveBeenCalled();
        expect(screen.getByRole("dialog", { name: "Convert to transfer" })).toBeInTheDocument();
    },
);

it.each([
    ["/demo", -100, 1, "Salary"],
    ["/demo", 100, 2, "Groceries"],
    ["/demo", 100, 3, "Savings goal"],
    ["/transactions", -100, 1, "Salary"],
    ["/transactions", 100, 2, "Groceries"],
    ["/transactions", 100, 3, "Savings goal"],
] as const)(
    "converts an off-budget transaction on %s with amount %i using budget category %i (%s)",
    async (path, amount, categoryId, categoryName) => {
        setPath(path);
        const original = tx(10, { accountId: 1, amount, categoryId: 2 });
        const snapshot = seed({
            accounts: [
                { id: 1, name: "Tracking", offBudget: true },
                { id: 2, name: "Budget" },
            ],
            groups: [
                { id: 1, kind: "income" },
                { id: 2, kind: "expense" },
                { id: 3, kind: "goal" },
            ],
            categories: [
                { id: 1, groupId: 1, name: "Salary" },
                { id: 2, groupId: 2, name: "Groceries" },
                { id: 3, groupId: 3, name: "Savings goal" },
                { id: 4, groupId: amount < 0 ? 1 : 2, name: "Archived", archived: true },
                { id: 5, groupId: 99, name: "Missing group" },
            ],
            transactions: [original],
        });
        const convert = vi
            .spyOn(api, "convertToTransfer")
            .mockResolvedValue({ transferId: "live" });
        vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
        const close = vi.fn();
        const { user } = renderUI(
            <ConvertTransferDialog
                transaction={original}
                accounts={snapshot.accounts}
                onClose={close}
            />,
        );
        expect(screen.queryByRole("button", { name: /category/i })).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: /account/ }));
        await user.click(await screen.findByRole("option", { name: "Budget", hidden: true }));
        expect(screen.getByRole("button", { name: "Create transfer" })).toBeDisabled();
        await user.click(
            screen.getByRole("button", {
                name: amount < 0 ? /Income category/ : /Budget category/,
            }),
        );
        expect(
            screen.queryByRole("option", { name: "Missing group", hidden: true }),
        ).not.toBeInTheDocument();
        expect(
            screen.queryByRole("option", { name: "Archived", hidden: true }),
        ).not.toBeInTheDocument();
        expect(
            screen.queryByRole("option", {
                name: amount < 0 ? "Groceries" : "Salary",
                hidden: true,
            }),
        ).not.toBeInTheDocument();
        if (amount < 0)
            expect(
                screen.queryByRole("option", { name: "Savings goal", hidden: true }),
            ).not.toBeInTheDocument();
        await user.click(await screen.findByRole("option", { name: categoryName, hidden: true }));
        await user.click(screen.getByRole("button", { name: "Create transfer" }));
        await waitFor(() => expect(close).toHaveBeenCalledOnce());
        if (path === "/demo") {
            expect(convert).not.toHaveBeenCalled();
            const after = useStore.getState().snapshot!;
            const pair = after.transactions.find((t) => t.id !== original.id)!;
            expect(pair).toMatchObject({ accountId: 2, amount: -amount, categoryId });
            expect(after.transactions.find((t) => t.id === original.id)).toMatchObject({
                accountId: 1,
                amount,
                categoryId: null,
                transferId: pair.transferId,
            });
        } else {
            expect(convert).toHaveBeenCalledExactlyOnceWith(10, 2, categoryId);
        }
    },
);

it("does not submit a hidden category after switching to another off-budget account", async () => {
    const snapshot = seed({
        accounts: [
            { id: 1, name: "Tracking", offBudget: true },
            { id: 2, name: "Budget" },
            { id: 3, name: "Other tracking", offBudget: true },
        ],
    });
    const convert = vi
        .spyOn(useStore.getState(), "convertToTransfer")
        .mockResolvedValue({ transferId: "pair", refreshError: null });
    const { user } = renderUI(
        <ConvertTransferDialog
            transaction={tx(10, { accountId: 1, amount: -100 })}
            accounts={snapshot.accounts}
            onClose={vi.fn()}
        />,
    );
    await user.click(screen.getByRole("button", { name: /To account/ }));
    await user.click(await screen.findByRole("option", { name: "Budget", hidden: true }));
    await user.click(screen.getByRole("button", { name: /Income category/ }));
    await user.click(await screen.findByRole("option", { name: "Salary", hidden: true }));
    await user.click(screen.getByRole("button", { name: /To account/ }));
    await user.click(await screen.findByRole("option", { name: "Other tracking", hidden: true }));
    expect(screen.queryByRole("button", { name: /category/i })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Create transfer" }));
    expect(convert).toHaveBeenCalledExactlyOnceWith(10, 3, undefined);
});

it.each([100, -100])(
    "blocks conversion of off-budget %i without matching categories",
    async (amount) => {
        const snapshot = seed({
            accounts: [
                { id: 1, name: "Tracking", offBudget: true },
                { id: 2, name: "Budget" },
            ],
            categories: [],
        });
        const { user } = renderUI(
            <ConvertTransferDialog
                transaction={tx(10, { accountId: 1, amount })}
                accounts={snapshot.accounts}
                onClose={vi.fn()}
            />,
        );
        await user.click(screen.getByRole("button", { name: /account/ }));
        await user.click(await screen.findByRole("option", { name: "Budget", hidden: true }));
        expect(screen.getByRole("button", { name: "Create transfer" })).toBeDisabled();
    },
);
