import { act, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TabHost from "../components/TabHost.jsx";
import AccountsPage from "./AccountsPage.jsx";
import {
    atDemo,
    buildSnapshot,
    demo,
    fireEvent,
    renderUI,
    resetStore,
    screen,
    seed,
    setPath,
} from "../test/render.jsx";
import { useStore } from "../store.js";
import { api } from "../api.js";
import type { UserEvent } from "@testing-library/user-event";
import type { Account } from "../types.js";

vi.mock("../api.js");

const account = (id: number, patch: Partial<Account> = {}): Partial<Account> => ({
    id,
    name: `Account ${id}`,
    type: "card",
    icon: "card",
    color: "#000",
    openingBalance: 0,
    archived: false,
    ...patch,
});

// account names collide with the type tags ("Card"), so match on the name node
const row = (name: string): HTMLElement => {
    const found = [...document.querySelectorAll<HTMLElement>(".account-row")].find(
        (r) => r.querySelector<HTMLElement>(".account-row__name")!.textContent === name,
    );
    if (!found) throw new Error(`Missing account row: ${name}`);
    return found;
};
const openMenu = async (user: UserEvent, name: string) => {
    await user.click(row(name).querySelector<HTMLElement>(".account-row__actions button")!);
};

describe("AccountsPage", () => {
    beforeEach(() => {
        resetStore();
        setPath("/");
        vi.clearAllMocks();
        vi.mocked(api.connectionsAvailable).mockResolvedValue([]);
        vi.spyOn(api, "reconcileHistory").mockResolvedValue([]);
        vi.mocked(api.accountTransactionCount).mockImplementation(async (id) => {
            const { snapshot, hiddenTx } = useStore.getState();
            return [...snapshot!.transactions, ...(hiddenTx ?? [])].filter(
                (t) => t.accountId === id,
            ).length;
        });
    });

    it("keeps the account list mounted until a refresh completes", () => {
        atDemo();
        const snapshot = demo();
        renderUI(<AccountsPage />);
        const first = row(snapshot.accounts[0]!.name);
        act(() => {
            useStore.setState({
                snapshot: { ...snapshot, accounts: [] },
                txProgress: { loaded: 1, total: 2 },
            });
        });
        expect(first).toBeVisible();
        expect(first.closest("[inert]")).not.toBeNull();
        act(() => {
            useStore.setState({ txProgress: null });
        });
        expect(first).not.toBeInTheDocument();
    });

    it("lists the demo accounts under the page heading", () => {
        atDemo();
        const data = demo();
        renderUI(<AccountsPage />);

        expect(screen.getByRole("heading", { name: "Accounts" })).toBeInTheDocument();
        expect(
            document.querySelectorAll<HTMLElement>(".account-row:not(.account-row_add)"),
        ).toHaveLength(data.accounts.length);
    });

    it("renders no rows and still offers a new account when there are none", () => {
        seed({ accounts: [] });
        renderUI(<AccountsPage />);

        expect(
            document.querySelectorAll<HTMLElement>(".account-row:not(.account-row_add)"),
        ).toHaveLength(0);
        expect(screen.getByRole("button", { name: /New account/ })).toBeInTheDocument();
    });

    it("opens a blank account editor from the New account button", async () => {
        seed();
        const { user } = renderUI(<AccountsPage />);

        await user.click(screen.getByRole("button", { name: /New account/ }));

        expect(useStore.getState().tabs).toEqual(
            expect.arrayContaining([expect.objectContaining({ kind: "account-edit", props: {} })]),
        );
    });

    it("identifies tracking balances in the list and explains them in the editor", async () => {
        seed({
            accounts: [account(1, { name: "Vault", type: "cash", offBudget: true }), account(2)],
            transactions: [{ id: 1, accountId: 1, amount: 100, date: "2026-01-01" }],
        });
        const { user } = renderUI(
            <>
                <AccountsPage />
                <TabHost />
            </>,
        );
        expect(screen.getByText("Off budget")).toHaveClass("tag_info");
        expect(screen.getByText("Cash")).toBeVisible();
        expect(screen.getByText("On budget")).toBeVisible();
        expect(screen.getByText("Card")).toHaveClass("tag_unknown");
        await openMenu(user, "Vault");
        await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
        const checkbox = await screen.findByRole("checkbox", { name: "Exclude from budget" });
        expect(checkbox).toBeChecked();
        expect(checkbox).toBeDisabled();
    });

    it("allows a new savings account to be excluded without changing its type", async () => {
        seed();
        const { user } = renderUI(
            <>
                <AccountsPage />
                <TabHost />
            </>,
        );
        await user.click(screen.getByRole("button", { name: /New account/ }));
        const checkbox = await screen.findByRole("checkbox", { name: "Exclude from budget" });
        expect(checkbox).not.toBeChecked();
        await user.click(checkbox);
        await user.click(screen.getByRole("button", { name: /Type.*Other/ }));
        expect(screen.queryByRole("option", { name: /tracking/i })).not.toBeInTheDocument();
        await user.click(screen.getByRole("option", { name: "Savings" }));
        expect(checkbox).toBeChecked();
    });

    it("does not delete before counting unloaded hidden history", async () => {
        seed({ accounts: [account(1), account(2)], transactions: [] });
        useStore.setState({ hiddenTx: null });
        const remove = vi.spyOn(useStore.getState(), "deleteAccount").mockResolvedValue();
        let resolveCount!: (total: number) => void;
        vi.mocked(api.accountTransactionCount).mockReturnValue(
            new Promise((resolve) => {
                resolveCount = resolve;
            }),
        );
        const { user } = renderUI(<AccountsPage />);
        await openMenu(user, "Account 1");
        await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
        expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Delete" }));
        expect(remove).not.toHaveBeenCalled();
        expect(screen.getByText("Counting transactions…")).toBeVisible();
        expect(api.accountTransactionCount).toHaveBeenCalledExactlyOnceWith(1);
        await act(async () => resolveCount(1001));
        expect(screen.getByText(/1001 transactions belong/)).toBeVisible();
        expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
        expect(useStore.getState().hiddenTx).toBeNull();
        await user.click(screen.getByRole("button", { name: /Move to/ }));
        await user.click(screen.getByRole("option", { name: "Account 2" }));
        await user.click(screen.getByRole("button", { name: "Delete" }));
        expect(remove).toHaveBeenCalledExactlyOnceWith(1, 2);
    });

    it.each(["Edit", "Delete"])("respects hidden history on %s", async (action) => {
        seed({
            accounts: [
                account(1),
                account(2, { name: "Vault", offBudget: true }),
                account(3, { name: "Reserve", offBudget: true }),
            ],
            transactions: [],
        });
        useStore.setState({
            hiddenTx: buildSnapshot({
                transactions: [
                    { id: 7, accountId: 2, date: "2026-01-02", amount: 300, hidden: true },
                ],
            }).transactions,
        });
        const { user } = renderUI(
            <>
                <AccountsPage />
                <TabHost />
            </>,
        );
        await openMenu(user, "Vault");
        await user.click(await screen.findByRole("menuitem", { name: action }));
        if (action === "Edit") {
            expect(
                await screen.findByRole("checkbox", { name: "Exclude from budget" }),
            ).toBeDisabled();
            return;
        }
        await user.click(await screen.findByRole("button", { name: /Move to/ }));
        expect(screen.getByRole("option", { name: "Reserve" })).toBeVisible();
        expect(screen.queryByRole("option", { name: "Account 1" })).not.toBeInTheDocument();
    });

    describe("balances", () => {
        it("adds each account's transactions to its opening balance", () => {
            seed({
                accounts: [
                    account(1, { name: "Card", openingBalance: 1_000_00 }),
                    account(2, { name: "Cash", openingBalance: 500_00 }),
                ],
                transactions: [
                    { id: 1, accountId: 1, categoryId: 2, amount: -250_00, date: "2026-03-01" },
                    { id: 2, accountId: 1, categoryId: 1, amount: 100_00, date: "2026-03-02" },
                    { id: 3, accountId: 2, categoryId: 2, amount: -900_00, date: "2026-03-03" },
                ],
            });
            renderUI(<AccountsPage />);

            const balance = (name: string) =>
                row(name).querySelector<HTMLElement>(".account-row__balance")!.textContent;
            expect(balance("Card")).toBe("850 ₽");
            expect(balance("Cash")).toBe("-400 ₽");
        });

        it("shows a converted total only when active account currencies differ", () => {
            seed({
                baseCurrency: "RUB",
                rates: [
                    { code: "RUB", rate: 1 },
                    { code: "GEL", rate: 30 },
                    { code: "USD", rate: 90 },
                ],
                accounts: [
                    account(1, { name: "Rubles", currency: "RUB", openingBalance: 1_000_00 }),
                    account(2, { name: "Lari", currency: "GEL", openingBalance: 100_00 }),
                    account(3, {
                        name: "Archived dollars",
                        currency: "USD",
                        openingBalance: 10_000_00,
                        archived: true,
                    }),
                ],
            });
            const { unmount } = renderUI(<AccountsPage />);
            expect(document.querySelector(".accounts-total__value")).toHaveTextContent("4 000 ₽");

            unmount();
            seed({
                baseCurrency: "RUB",
                accounts: [
                    account(1, { currency: "RUB", openingBalance: 1_000_00 }),
                    account(2, { currency: "RUB", openingBalance: 100_00 }),
                ],
            });
            renderUI(<AccountsPage />);
            expect(document.querySelector(".accounts-total")).not.toBeInTheDocument();
        });
    });

    describe("tags", () => {
        it("labels an account by type and marks archived ones", () => {
            seed({
                accounts: [
                    account(1, { name: "Everyday", type: "card" }),
                    account(2, { name: "Rainy day", type: "savings", archived: true }),
                ],
            });
            renderUI(<AccountsPage />);

            const tags = (name: string) =>
                [...row(name).querySelectorAll<HTMLElement>(".tag")].map((t) => t.textContent);
            expect(tags("Everyday")).toEqual(["Card", "On budget"]);
            expect(tags("Rainy day")).toEqual(["Savings", "On budget", "archived"]);
        });

        it("only calls a connection synced when it really is connected", () => {
            seed({
                connections: [
                    { id: 1, status: "connected" },
                    { id: 2, status: "error" },
                    { id: 3, status: "pending" },
                ],
                accounts: [
                    account(1, { name: "Working", connectionId: 1 }),
                    account(2, { name: "Broken", connectionId: 2 }),
                    account(3, { name: "Waiting", connectionId: 3 }),
                    account(4, { name: "Manual" }),
                ],
            });
            renderUI(<AccountsPage />);

            const connTag = (name: string) => row(name).querySelectorAll<HTMLElement>(".tag")[2];
            expect(connTag("Working")).toHaveTextContent("synced");
            expect(connTag("Working")).toHaveClass("tag_success");
            expect(connTag("Broken")).toHaveTextContent("error");
            expect(connTag("Broken")).toHaveClass("tag_danger");
            expect(connTag("Waiting")).toHaveTextContent("pending");
            expect(connTag("Waiting")).toHaveClass("tag_info");
            expect(connTag("Manual")).toBeUndefined();
        });
    });

    describe("row menu", () => {
        it("opens the account editor for the row", async () => {
            seed({ accounts: [account(1, { name: "Card" })] });
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Edit" }));

            expect(useStore.getState().tabs).toEqual(
                expect.arrayContaining([
                    expect.objectContaining({ kind: "account-edit", props: { accountId: 1 } }),
                ]),
            );
        });

        it("opens the delete dialog", async () => {
            seed({ accounts: [account(1, { name: "Card" })] });
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Delete" }));

            expect(screen.getByRole("dialog")).toHaveTextContent("Delete Card");
        });

        it("names the connection action after whether one already exists", async () => {
            seed({
                connections: [{ id: 1, status: "connected" }],
                accounts: [account(1, { name: "Card", connectionId: 1 })],
            });
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            expect(await screen.findByRole("menuitem", { name: "Bank sync" })).toBeInTheDocument();
            expect(
                screen.queryByRole("menuitem", { name: "Connect bank" }),
            ).not.toBeInTheDocument();
        });

        it("archives an account through the menu", async () => {
            seed({ accounts: [account(1, { name: "Card" })] });
            const patchAccount = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Archive" }));

            expect(patchAccount).toHaveBeenCalledWith(1, { archived: true });
        });

        it("unarchives an already archived account", async () => {
            seed({ accounts: [account(1, { name: "Card", archived: true })] });
            const patchAccount = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Unarchive" }));

            expect(patchAccount).toHaveBeenCalledWith(1, { archived: false });
        });

        it("warns when archiving fails instead of failing silently", async () => {
            seed({ accounts: [account(1, { name: "Card" })] });
            vi.spyOn(useStore.getState(), "patchAccount").mockRejectedValue(new Error("offline"));
            const notify = vi.spyOn(useStore.getState(), "notify");
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Archive" }));

            await vi.waitFor(() =>
                expect(notify).toHaveBeenCalledWith(
                    expect.objectContaining({
                        title: "Failed to update account",
                        theme: "danger",
                    }),
                ),
            );
        });

        it("counts the account's transactions into the delete dialog", async () => {
            seed({
                accounts: [account(1, { name: "Card" }), account(2, { name: "Cash" })],
                transactions: [
                    { id: 1, accountId: 1, categoryId: 2, amount: -100, date: "2026-03-01" },
                    { id: 2, accountId: 1, categoryId: 2, amount: -100, date: "2026-03-02" },
                    { id: 3, accountId: 2, categoryId: 2, amount: -100, date: "2026-03-03" },
                ],
            });
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Delete" }));

            expect(screen.getByRole("dialog")).toHaveTextContent("2");
            await user.click(screen.getByRole("button", { name: "Cancel" }));
            expect(screen.queryByRole("dialog")).toBeNull();
        });
    });

    describe("drag and drop reordering", () => {
        const twoAccounts = () =>
            seed({
                accounts: [account(1, { name: "First" }), account(2, { name: "Second" })],
            });

        const dragFirstDown = (container: HTMLElement) => {
            const grip = container.querySelector<HTMLElement>(".account-row__grip")!;
            vi.spyOn(
                grip.closest<HTMLElement>(".account-row")!,
                "getBoundingClientRect",
            ).mockReturnValue(DOMRect.fromRect({ height: 40 }));
            fireEvent.pointerDown(grip, { button: 0, clientY: 100 });
            fireEvent.pointerMove(document, { clientY: 150 });
            fireEvent.pointerUp(document);
        };

        it("gives every row a grip", () => {
            twoAccounts();
            const { container } = renderUI(<AccountsPage />);

            expect(container.querySelectorAll<HTMLElement>(".account-row__grip")).toHaveLength(2);
        });

        it("reorders the accounts and persists the new order", () => {
            twoAccounts();
            const reorder = vi.spyOn(api, "reorderAccounts").mockResolvedValue();
            const { container } = renderUI(<AccountsPage />);

            dragFirstDown(container);

            expect(useStore.getState().snapshot!.accounts.map((a) => a.id)).toEqual([2, 1]);
            expect(reorder).toHaveBeenCalledWith([2, 1]);
        });

        it("leaves the order alone when a right click starts on the grip", () => {
            twoAccounts();
            const reorder = vi.spyOn(api, "reorderAccounts").mockResolvedValue();
            const { container } = renderUI(<AccountsPage />);

            const grip = container.querySelector<HTMLElement>(".account-row__grip")!;
            fireEvent.pointerDown(grip, { button: 2, clientY: 100 });
            fireEvent.pointerMove(document, { clientY: 150 });
            fireEvent.pointerUp(document);

            expect(useStore.getState().snapshot!.accounts.map((a) => a.id)).toEqual([1, 2]);
            expect(reorder).not.toHaveBeenCalled();
        });

        it("keeps the reorder local while on the demo", () => {
            atDemo();
            twoAccounts();
            const reorder = vi.spyOn(api, "reorderAccounts").mockResolvedValue();
            const { container } = renderUI(<AccountsPage />);

            dragFirstDown(container);

            expect(useStore.getState().snapshot!.accounts.map((a) => a.id)).toEqual([2, 1]);
            expect(reorder).not.toHaveBeenCalled();
        });

        it("does nothing when the drag ends on the same row it began", () => {
            twoAccounts();
            const reorder = vi.spyOn(api, "reorderAccounts").mockResolvedValue();
            const { container } = renderUI(<AccountsPage />);

            const grip = container.querySelector<HTMLElement>(".account-row__grip")!;
            vi.spyOn(
                grip.closest<HTMLElement>(".account-row")!,
                "getBoundingClientRect",
            ).mockReturnValue(DOMRect.fromRect({ height: 40 }));
            fireEvent.pointerDown(grip, { button: 0, clientY: 100 });
            // half a row of travel rounds to the same index -> no move
            fireEvent.pointerMove(document, { clientY: 115 });
            fireEvent.pointerUp(document);

            expect(useStore.getState().snapshot!.accounts.map((a) => a.id)).toEqual([1, 2]);
            expect(reorder).not.toHaveBeenCalled();
        });

        it("clamps the target to the last row when dragged far past the end", () => {
            twoAccounts();
            const reorder = vi.spyOn(api, "reorderAccounts").mockResolvedValue();
            const { container } = renderUI(<AccountsPage />);

            const grip = container.querySelector<HTMLElement>(".account-row__grip")!;
            vi.spyOn(
                grip.closest<HTMLElement>(".account-row")!,
                "getBoundingClientRect",
            ).mockReturnValue(DOMRect.fromRect({ height: 40 }));
            fireEvent.pointerDown(grip, { button: 0, clientY: 100 });
            // 10 rows of travel, only 2 rows exist -> clamped to index 1
            fireEvent.pointerMove(document, { clientY: 500 });
            fireEvent.pointerUp(document);

            expect(reorder).toHaveBeenCalledWith([2, 1]);
        });

        it("moves a middle account to the end, keeping the others in order", () => {
            seed({
                accounts: [
                    account(1, { name: "First" }),
                    account(2, { name: "Second" }),
                    account(3, { name: "Third" }),
                ],
            });
            const reorder = vi.spyOn(api, "reorderAccounts").mockResolvedValue();
            renderUI(<AccountsPage />);

            const grip = row("Second").querySelector<HTMLElement>(".account-row__grip")!;
            vi.spyOn(
                grip.closest<HTMLElement>(".account-row")!,
                "getBoundingClientRect",
            ).mockReturnValue(DOMRect.fromRect({ height: 40 }));
            fireEvent.pointerDown(grip, { button: 0, clientY: 100 });
            fireEvent.pointerMove(document, { clientY: 140 });
            fireEvent.pointerUp(document);

            expect(reorder).toHaveBeenCalledWith([1, 3, 2]);
            expect(useStore.getState().snapshot!.accounts.map((a) => a.id)).toEqual([1, 3, 2]);
        });

        it("marks only the dragged row and lifts it, shifting the others out of the way", () => {
            seed({
                accounts: [
                    account(1, { name: "First" }),
                    account(2, { name: "Second" }),
                    account(3, { name: "Third" }),
                ],
            });
            renderUI(<AccountsPage />);

            const grip = row("First").querySelector<HTMLElement>(".account-row__grip")!;
            vi.spyOn(
                grip.closest<HTMLElement>(".account-row")!,
                "getBoundingClientRect",
            ).mockReturnValue(DOMRect.fromRect({ height: 40 }));
            fireEvent.pointerDown(grip, { button: 0, clientY: 100 });
            fireEvent.pointerMove(document, { clientY: 140 });

            const first = row("First");
            const second = row("Second");
            const third = row("Third");
            expect(first).toHaveClass("account-row_dragging");
            expect(second).not.toHaveClass("account-row_dragging");
            expect(third).not.toHaveClass("account-row_dragging");

            expect(first.style.transform).toBe("translateY(40px)");
            expect(first.style.zIndex).toBe("2");
            expect(first.style.transition).toBe("none");
            // one row of travel: only the passed-over row shifts up, the untouched one stays put
            expect(second.style.transform).toBe("translateY(-40px)");
            expect(third.style.transform).toBe("translateY(0px)");

            fireEvent.pointerUp(document);
        });

        it("clamps the lifted row's own transform to the list bounds", () => {
            twoAccounts();
            renderUI(<AccountsPage />);

            const grip = row("First").querySelector<HTMLElement>(".account-row__grip")!;
            vi.spyOn(
                grip.closest<HTMLElement>(".account-row")!,
                "getBoundingClientRect",
            ).mockReturnValue(DOMRect.fromRect({ height: 40 }));
            fireEvent.pointerDown(grip, { button: 0, clientY: 100 });
            // dragging the first row upward past the top clamps its transform at 0
            fireEvent.pointerMove(document, { clientY: 20 });
            expect(row("First").style.transform).toBe("translateY(0px)");

            fireEvent.pointerUp(document);
        });

        const threeAccounts = () =>
            seed({
                accounts: [
                    account(1, { name: "First" }),
                    account(2, { name: "Second" }),
                    account(3, { name: "Third" }),
                ],
            });

        const startDrag = (name: string) => {
            const grip = row(name).querySelector<HTMLElement>(".account-row__grip")!;
            vi.spyOn(
                grip.closest<HTMLElement>(".account-row")!,
                "getBoundingClientRect",
            ).mockReturnValue(DOMRect.fromRect({ height: 40 }));
            fireEvent.pointerDown(grip, { button: 0, clientY: 100 });
            return grip;
        };

        it("shifts the passed-over rows down when a lower row is dragged up", () => {
            threeAccounts();
            renderUI(<AccountsPage />);

            startDrag("Third");
            // drag the last row up two rows onto the first row's slot
            fireEvent.pointerMove(document, { clientY: 20 });

            const first = row("First");
            const second = row("Second");
            const third = row("Third");
            expect(third).toHaveClass("account-row_dragging");
            expect(first).not.toHaveClass("account-row_dragging");
            // the two rows it passes (indices 0 and 1, both >= target 0 and < from 2) shift down
            expect(first.style.transform).toBe("translateY(40px)");
            expect(second.style.transform).toBe("translateY(40px)");
            expect(third.style.transform).toBe("translateY(-80px)");
            expect(third.style.zIndex).toBe("2");
            expect(third.style.transition).toBe("none");

            fireEvent.pointerUp(document);
        });

        it("shifts exactly the rows between source and target when dragging one row up", () => {
            threeAccounts();
            renderUI(<AccountsPage />);

            startDrag("Third");
            // drag the last row up a single row: only the middle row is passed over
            fireEvent.pointerMove(document, { clientY: 60 });

            expect(row("First").style.transform).toBe("translateY(0px)");
            expect(row("Second").style.transform).toBe("translateY(40px)");
            expect(row("Third").style.transform).toBe("translateY(-40px)");

            fireEvent.pointerUp(document);
        });

        it("shifts only the rows up to the target when a middle row is dragged down", () => {
            threeAccounts();
            renderUI(<AccountsPage />);

            startDrag("First");
            // drag the first row down a single row onto the middle slot
            fireEvent.pointerMove(document, { clientY: 140 });

            // only the second row (i > 0 and i <= 1) shifts up; the third stays put
            expect(row("First").style.transform).toBe("translateY(40px)");
            expect(row("Second").style.transform).toBe("translateY(-40px)");
            expect(row("Third").style.transform).toBe("translateY(0px)");

            fireEvent.pointerUp(document);
        });

        it("clamps a lower dragged row's own transform to the bottom bound", () => {
            threeAccounts();
            renderUI(<AccountsPage />);

            startDrag("Second");
            // drag the middle row far past the end: its own transform clamps at one row
            fireEvent.pointerMove(document, { clientY: 900 });
            expect(row("Second").style.transform).toBe("translateY(40px)");

            fireEvent.pointerUp(document);
        });

        it("clamps a lower dragged row's own transform to the top bound", () => {
            threeAccounts();
            renderUI(<AccountsPage />);

            startDrag("Second");
            // drag the middle row far past the top: its own transform clamps at minus one row
            fireEvent.pointerMove(document, { clientY: -900 });
            expect(row("Second").style.transform).toBe("translateY(-40px)");

            fireEvent.pointerUp(document);
        });

        it("gives rows no inline transform before any drag starts", () => {
            twoAccounts();
            renderUI(<AccountsPage />);

            expect(row("First").style.transform).toBe("");
            expect(row("Second").style.transform).toBe("");
            expect(row("First")).not.toHaveClass("account-row_dragging");
        });

        it("locks and restores text selection around the drag", () => {
            twoAccounts();
            vi.spyOn(api, "reorderAccounts").mockResolvedValue();
            const { container } = renderUI(<AccountsPage />);

            const grip = container.querySelector<HTMLElement>(".account-row__grip")!;
            vi.spyOn(
                grip.closest<HTMLElement>(".account-row")!,
                "getBoundingClientRect",
            ).mockReturnValue(DOMRect.fromRect({ height: 40 }));
            fireEvent.pointerDown(grip, { button: 0, clientY: 100 });
            expect(document.body.style.userSelect).toBe("none");

            fireEvent.pointerMove(document, { clientY: 150 });
            fireEvent.pointerUp(document);
            expect(document.body.style.userSelect).toBe("");
        });
    });

    describe("more coverage", () => {
        it("passes the computed balance into the reconcile tab", async () => {
            seed({
                accounts: [account(1, { name: "Card", openingBalance: 1_000_00 })],
                transactions: [
                    { id: 1, accountId: 1, categoryId: 2, amount: -300_00, date: "2026-03-01" },
                ],
            });
            const { user } = renderUI(
                <>
                    <AccountsPage />
                    <TabHost />
                </>,
            );

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Reconcile" }));

            const dialog = screen.getByRole("complementary");
            expect(dialog).toHaveTextContent("Computed balance");
            expect(dialog.querySelector<HTMLElement>(".num")!.textContent).toBe(
                new Intl.NumberFormat(undefined, {
                    style: "currency",
                    currency: "RUB",
                    minimumFractionDigits: 0,
                }).format(700),
            );
        });

        it("reconcile tab shows a zero balance for an account with no data", async () => {
            seed({ accounts: [account(9, { name: "Empty", openingBalance: 0 })] });
            const { user } = renderUI(
                <>
                    <AccountsPage />
                    <TabHost />
                </>,
            );

            await openMenu(user, "Empty");
            await user.click(await screen.findByRole("menuitem", { name: "Reconcile" }));

            expect(
                screen.getByRole("complementary").querySelector<HTMLElement>(".num")!.textContent,
            ).toBe(
                new Intl.NumberFormat(undefined, {
                    style: "currency",
                    currency: "RUB",
                    minimumFractionDigits: 0,
                }).format(0),
            );
        });

        it("reports zero transactions in the delete dialog for an untouched account", async () => {
            seed({
                accounts: [account(1, { name: "Card" }), account(2, { name: "Cash" })],
                transactions: [
                    { id: 1, accountId: 2, categoryId: 2, amount: -100, date: "2026-03-01" },
                ],
            });
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Delete" }));

            expect(screen.getByRole("dialog")).toHaveTextContent(
                "No transactions belong to this account.",
            );
        });

        it("shows no connection tag for a dangling connection id", () => {
            seed({
                connections: [{ id: 1, status: "connected" }],
                accounts: [account(1, { name: "Orphan", connectionId: 99 })],
            });
            renderUI(<AccountsPage />);

            expect(row("Orphan").querySelectorAll<HTMLElement>(".tag")).toHaveLength(2);
            expect(
                row("Orphan").querySelector<HTMLElement>(".account-row__main")!,
            ).not.toHaveTextContent("synced");
        });

        it("shows no connection tag when the account has no connection id", () => {
            seed({
                connections: [{ id: 1, status: "connected" }],
                accounts: [account(1, { name: "Manual" })],
            });
            renderUI(<AccountsPage />);

            expect(row("Manual").querySelectorAll<HTMLElement>(".tag")).toHaveLength(2);
        });

        it("falls back to the raw type when it has no friendly label", () => {
            seed({ accounts: [account(1, { name: "Odd", type: "crypto" })] });
            renderUI(<AccountsPage />);

            expect(
                [...row("Odd").querySelectorAll<HTMLElement>(".tag")].map((t) => t.textContent),
            ).toEqual(["crypto", "On budget"]);
        });

        it("labels each known account type", () => {
            seed({
                accounts: [
                    account(1, { name: "C", type: "card" }),
                    account(2, { name: "M", type: "cash" }),
                    account(3, { name: "S", type: "savings" }),
                    account(4, { name: "O", type: "other" }),
                ],
            });
            renderUI(<AccountsPage />);

            const typeTag = (name: string) =>
                row(name).querySelector<HTMLElement>(".tag")!.textContent;
            expect(typeTag("C")).toBe("Card");
            expect(typeTag("M")).toBe("Cash");
            expect(typeTag("S")).toBe("Savings");
            expect(typeTag("O")).toBe("Other");
        });

        it("renders the account badge at the row size", () => {
            seed({ accounts: [account(1, { name: "Card" })] });
            renderUI(<AccountsPage />);

            const badge = row("Card").querySelector<HTMLElement>(".acct-badge")!;
            expect(badge.style.width).toBe("32px");
            expect(badge.style.height).toBe("32px");
        });

        it("opens the account editor with a stable per-account tab key", async () => {
            seed({ accounts: [account(7, { name: "Card" })] });
            const openTab = vi.spyOn(useStore.getState(), "openTab");
            const { user } = renderUI(<AccountsPage />);

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Edit" }));

            expect(openTab).toHaveBeenCalledWith(
                "account-edit",
                { accountId: 7 },
                "account-edit:7",
            );
        });

        it("waits for the account snapshot before restoring a bank sync tab", async () => {
            useStore.setState({ snapshot: null });
            useStore.getState().openTab("bank-sync", { accountId: 1 }, "bank-sync:1");
            renderUI(<TabHost />);
            expect(useStore.getState().tabs).toHaveLength(1);
            expect(api.connectionsAvailable).not.toHaveBeenCalled();
            act(() => {
                const snapshot = seed({ accounts: [account(1)] });
                delete snapshot.connections;
                useStore.setState({ snapshot });
            });
            expect(await screen.findByText("Bank sync — Account 1")).toBeVisible();
            expect(api.syncConnection).not.toHaveBeenCalled();
            fireEvent.click(screen.getByRole("button", { name: "Close Bank sync" }));
            expect(useStore.getState().tabs).toHaveLength(0);
        });

        it("keeps a single sync running across collapse and navigation without taking focus", async () => {
            seed({
                connections: [
                    { id: 3, status: "connected", lastSync: null },
                    { id: 7, status: "connected", lastSync: null },
                ],
                accounts: [account(1, { connectionId: 7 })],
            });
            let answer!: () => void;
            const sync = vi.spyOn(useStore.getState(), "syncConnection").mockImplementation(
                () =>
                    new Promise((resolve) => {
                        answer = () => resolve({ status: "awaiting_sms", cancelRunId: "saved" });
                    }),
            );
            const cancel = vi
                .spyOn(useStore.getState(), "cancelConnectionSync")
                .mockResolvedValue();
            const { user, rerender } = renderUI(
                <>
                    <AccountsPage />
                    <TabHost />
                </>,
            );
            for (let i = 0; i < 2; i++) {
                await openMenu(user, "Account 1");
                await user.click(await screen.findByRole("menuitem", { name: "Bank sync" }));
            }
            expect(screen.queryByRole("dialog")).toBeNull();
            expect(useStore.getState().tabs.map((t) => t.props)).toEqual([{ accountId: 1 }]);
            await user.click(await screen.findByRole("button", { name: "Sync now" }));
            expect(await screen.findByText("Syncing…")).toBeVisible();
            await user.click(screen.getByRole("button", { name: "Collapse Bank sync" }));
            rerender(
                <>
                    <main tabIndex={-1}>
                        <input aria-label="Transaction search" />
                    </main>
                    <TabHost />
                </>,
            );
            const search = screen.getByLabelText("Transaction search");
            await user.type(search, "Lunch");
            await act(async () => answer());
            expect(search).toHaveFocus();
            await user.click(screen.getByRole("button", { name: "Expand Bank sync" }));
            expect(screen.getByLabelText("SMS code")).toBeVisible();
            expect(search).toHaveValue("Lunch");
            expect(sync).toHaveBeenCalledExactlyOnceWith(7);
            expect(cancel).not.toHaveBeenCalled();
            await user.click(screen.getByRole("button", { name: "Close Bank sync" }));
            expect(cancel).toHaveBeenCalledExactlyOnceWith(7, "saved");
            expect(screen.getByRole("main")).toHaveFocus();
        });

        it("hands the existing connection to the bank sync tab", async () => {
            seed({
                connections: [{ id: 1, status: "connected", lastSync: null }],
                accounts: [account(1, { name: "Card", connectionId: 1 })],
            });
            const { user } = renderUI(
                <>
                    <AccountsPage />
                    <TabHost />
                </>,
            );

            await openMenu(user, "Card");
            await user.click(await screen.findByRole("menuitem", { name: "Bank sync" }));

            await screen.findByText("Last sync");
            const dialog = screen.getByRole("complementary");
            expect(dialog).toHaveTextContent("Last sync");
            expect(dialog).not.toHaveTextContent("Connect & sync");
            await user.click(screen.getByRole("button", { name: "Close Bank sync" }));
            await waitFor(() =>
                expect(row("Card").querySelector(".account-row__actions button")).toHaveFocus(),
            );
        });

        it("returns focus to the originating menu even when opened without prior focus", async () => {
            seed({ accounts: [account(1), account(2)] });
            const { user } = renderUI(
                <>
                    <AccountsPage />
                    <TabHost />
                </>,
            );
            const trigger = row("Account 1").querySelector<HTMLButtonElement>(
                ".account-row__actions button",
            )!;
            fireEvent.click(trigger);
            await user.click(await screen.findByRole("menuitem", { name: "Connect bank" }));
            expect(await screen.findByText("Bank sync — Account 1")).toBeVisible();
            expect(screen.queryByRole("dialog")).toBeNull();
            await user.click(await screen.findByRole("button", { name: "Close Bank sync" }));
            await waitFor(() => expect(screen.queryByRole("complementary")).toBeNull());
            await act(
                async () => new Promise<void>((resolve) => requestAnimationFrame(() => resolve())),
            );
            expect(trigger).toHaveFocus();
        });

        it("closes without focusing another account when the current row disappears", async () => {
            seed({ accounts: [account(1), account(2)] });
            const { user } = renderUI(
                <>
                    <AccountsPage />
                    <TabHost />
                </>,
            );
            await openMenu(user, "Account 1");
            await user.click(await screen.findByRole("menuitem", { name: "Connect bank" }));
            await screen.findByRole("complementary");
            act(() => {
                seed({ accounts: [account(2)] });
            });
            await waitFor(() => expect(screen.queryByRole("complementary")).toBeNull());
            expect(useStore.getState().tabs).toEqual([]);
            expect(document.activeElement).toBe(document.body);
            expect(
                row("Account 2").querySelector(".account-row__actions button"),
            ).not.toHaveFocus();
        });

        it("opens a new blank account tab with its own key", async () => {
            seed({ accounts: [account(1, { name: "Card" })] });
            const openTab = vi.spyOn(useStore.getState(), "openTab");
            const { user } = renderUI(<AccountsPage />);

            await user.click(screen.getByRole("button", { name: /New account/ }));

            expect(openTab).toHaveBeenCalledWith("account-edit", {}, "account-new");
        });
    });
});
