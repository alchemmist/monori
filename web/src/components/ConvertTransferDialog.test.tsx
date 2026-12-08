import { beforeEach, expect, it, vi } from "vitest";
import { renderUI, resetStore, screen, seed, tx, waitFor } from "../test/render.jsx";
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
            .mockResolvedValue("transfer");
        const close = vi.fn();
        const { user } = renderUI(
            <ConvertTransferDialog
                transaction={tx(10, { amount, accountId: 1 })}
                accounts={snapshot.accounts}
                onClose={close}
            />,
        );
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
        expect(convert).toHaveBeenCalledExactlyOnceWith(10, 2);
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
