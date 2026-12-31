import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { api, ApiConflict } from "../api.js";
import { useStore } from "../store.js";
import type { ImportRow } from "../types.js";
import ImportPanel from "./ImportPanel.jsx";

const clearStorage = () => {
    const storage: unknown = Reflect.get(globalThis, "localStorage");
    if (typeof storage !== "object" || storage === null) return;
    const clear: unknown = Reflect.get(storage, "clear");
    if (typeof clear === "function") Reflect.apply(clear, storage, []);
};

const csv = (name = "statement.csv") => new File(["date,amount\n"], name, { type: "text/csv" });

const upload = (container: HTMLElement, file = csv()) =>
    fireEvent.change(container.querySelector<HTMLElement>('input[type="file"]')!, {
        target: { files: [file] },
    });

const accounts = [
    { id: 1, name: "Card", archived: false },
    { id: 2, name: "Cash", archived: false },
];

describe("ImportPanel", () => {
    beforeEach(() => {
        resetStore();
        seed({ accounts });
        vi.clearAllMocks();
        clearStorage();
        if (!window.visualViewport) {
            Object.defineProperty(window, "visualViewport", {
                configurable: true,
                value: { addEventListener: () => {}, removeEventListener: () => {} },
            });
        }
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it("shows the empty prompt before any file is chosen", () => {
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        expect(screen.getByText(/Upload a bank CSV\./)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Upload bank CSV" })).toBeInTheDocument();
        expect(container.querySelector<HTMLElement>('input[type="file"]')!).toBeInTheDocument();
    });

    it("clicking the upload button opens the hidden file input", async () => {
        const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);
        const input = container.querySelector<HTMLElement>('input[type="file"]')!;
        const click = vi.spyOn(input, "click");
        await user.click(screen.getByRole("button", { name: "Upload bank CSV" }));
        expect(click).toHaveBeenCalled();
    });

    it("previews an uploaded statement, imports the fresh rows and closes", async () => {
        const originalConsoleError = console.error;
        vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
            if (
                args.some(
                    (arg) =>
                        typeof arg === "string" && arg.includes("invalid value for the `left`"),
                )
            ) {
                return;
            }
            originalConsoleError(...args);
        });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "*2947",
                    description: "Coffee",
                    amount: -45000,
                    accountId: 1,
                    categoryId: 2,
                    duplicate: false,
                },
                {
                    date: "2026-07-02",
                    card: "*2947",
                    description: "Old",
                    amount: -100,
                    accountId: 1,
                    categoryId: null,
                    duplicate: true,
                },
            ],
            errors: [],
        });
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockResolvedValue({ inserted: 1 });
        const close = vi.fn();
        const { container } = renderUI(<ImportPanel onClose={close} />);

        upload(container, csv("july.csv"));
        await waitFor(() => expect(api.importPreview).toHaveBeenCalledWith("date,amount\n"));
        expect(await screen.findByText("july.csv")).toBeInTheDocument();
        expect(screen.getByText("1 new")).toBeInTheDocument();
        expect(screen.getByText("1 duplicates skipped")).toBeInTheDocument();
        expect(screen.getByText("Coffee")).toBeInTheDocument();
        expect(screen.getByText("03.07")).toBeInTheDocument();
        expect(screen.getByText("03.07.2026")).toBeInTheDocument();

        const importButton = screen.getByRole("button", { name: "Import 1" });
        expect(importButton).toBeEnabled();
        fireEvent.click(importButton);
        await waitFor(() =>
            expect(commit).toHaveBeenCalledWith([
                expect.objectContaining({ description: "Coffee" }),
                expect.objectContaining({ description: "Old", duplicate: true }),
            ]),
        );
        await waitFor(() => expect(close).toHaveBeenCalled());
    });

    it("preserves numeric zero identifiers in the account and category pickers", async () => {
        seed({
            accounts: [{ id: 0, name: "Wallet" }],
            groups: [{ id: 1, kind: "expense" }],
            categories: [{ id: 0, groupId: 1, name: "Food" }],
        });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-01",
                    amount: -100,
                    description: "Cafe",
                    accountId: 0,
                    categoryId: 0,
                },
            ],
            errors: [],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await screen.findByText("Cafe");
        expect(screen.getByRole("button", { name: "Wallet" })).toBeVisible();
        expect(screen.getByRole("button", { name: "Food" })).toBeVisible();
        expect(screen.getByRole("button", { name: "Import 1" })).toBeEnabled();
    });

    it("distinguishes credits, duplicates and missing cards in the preview", async () => {
        const row = { date: "2026-07-03", accountId: 1 };
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                { ...row, description: "Credit", amount: 1250, currency: "USD", card: "*1234" },
                { ...row, description: "Debit", amount: -300, duplicate: true, card: "" },
                { ...row, description: "Zero", amount: 0 },
            ],
            errors: [],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        const credit = await screen.findByText("12,50 USD");
        expect(credit).toHaveClass("money_pos");
        expect(credit.closest("tr")).toHaveStyle({ opacity: "1" });
        const debit = screen.getByText("-3 ₽");
        expect(debit).not.toHaveClass("money_pos");
        expect(debit.closest("tr")).toHaveStyle({ opacity: "0.48" });
        expect(screen.getByText("0 ₽")).not.toHaveClass("money_pos");
        expect(screen.getByText("*1234")).toBeInTheDocument();
        expect(screen.getAllByText("—")).toHaveLength(2);
        expect(screen.queryByText(/need an account|unparsed lines|checking duplicates/)).toBeNull();
        expect(screen.queryByText(/Choose an account for every/)).toBeNull();
    });

    it("offers both active income and expense categories for a zero amount", async () => {
        seed({
            accounts: [...accounts, { id: 3, name: "Closed", archived: true }],
            groups: [
                { id: 1, kind: "income" },
                { id: 2, kind: "expense" },
                { id: 3, kind: "goal" },
            ],
            categories: [
                { id: 1, groupId: 1, name: "Salary" },
                { id: 2, groupId: 2, name: "Food" },
                { id: 3, groupId: 3, name: "Trip" },
                { id: 4, groupId: 2, name: "Retired", archived: true },
                { id: 5, groupId: 99, name: "Missing group" },
            ],
        });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [{ date: "2026-07-01", amount: 0, description: "Adjustment", accountId: 1 }],
            errors: [],
        });
        const { user, container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await screen.findByText("Adjustment");
        expect(screen.queryByText("Set account for all rows")).toBeNull();
        await user.click(screen.getByRole("button", { name: "Card" }));
        expect(await screen.findByRole("option", { name: "Cash" })).toBeVisible();
        expect(screen.queryByRole("option", { name: "Closed" })).toBeNull();
        await user.keyboard("{Escape}");
        await user.click(screen.getByRole("button", { name: "Uncategorized" }));
        expect(await screen.findByRole("option", { name: "Salary" })).toBeVisible();
        expect(screen.getByRole("option", { name: "Food" })).toBeVisible();
        expect(screen.queryByRole("option", { name: /Trip|Retired|Missing group/ })).toBeNull();
    });

    it.each(["success", "error"])(
        "ignores a late duplicate check %s after replacing the CSV",
        async (result) => {
            const row = { date: "2026-07-01", amount: -300, accountId: 1 };
            vi.spyOn(api, "importPreview")
                .mockResolvedValueOnce({ rows: [{ ...row, description: "First" }], errors: [] })
                .mockResolvedValueOnce({ rows: [{ ...row, description: "Second" }], errors: [] });
            let resolve!: (value: Awaited<ReturnType<typeof api.importDuplicates>>) => void;
            let reject!: (error: Error) => void;
            vi.spyOn(api, "importDuplicates").mockReturnValue(
                new Promise((ok, fail) => {
                    resolve = ok;
                    reject = fail;
                }),
            );
            const notify = vi.spyOn(useStore.getState(), "notify");
            const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);
            upload(container, csv("first.csv"));
            await user.click(await screen.findByRole("button", { name: "Card" }));
            await user.click(await screen.findByRole("option", { name: "Cash" }));
            expect(screen.getByText("Refreshing preview")).toBeInTheDocument();
            expect(screen.queryByText(/duplicates skipped/)).toBeNull();
            expect(screen.queryByText("Refresh preview")).toBeNull();
            expect(screen.queryByText(/Comment:/)).toBeNull();
            expect(screen.getByRole("button", { name: "Import 1" })).toBeDisabled();
            upload(container, csv("second.csv"));
            await screen.findByText("Second");
            expect(screen.queryByText("Refreshing preview")).toBeNull();
            expect(container.querySelector(".import-comment")).toBeNull();
            await act(async () => {
                if (result === "success")
                    resolve({
                        duplicates: [true],
                        predictions: [{ categoryId: null, comment: "" }],
                    });
                else reject(new Error("stale"));
            });
            expect(screen.getByRole("button", { name: "Import 1" })).toBeEnabled();
            expect(notify).not.toHaveBeenCalled();
        },
    );

    it.each(["RUB", "USD"])(
        "offers bulk assignment only for one statement currency (RUB + %s)",
        async (currency) => {
            seed({
                accounts: [
                    { ...accounts[0]!, currency: "RUB" },
                    { ...accounts[1]!, currency: "USD" },
                ],
            });
            const row = { date: "2026-07-01", amount: -100, accountId: null };
            vi.spyOn(api, "importPreview").mockResolvedValue({
                rows: [
                    { ...row, description: "First", currency: "RUB" },
                    { ...row, description: "Second", currency },
                ],
                errors: [],
            });
            const { user, container } = renderUI(<ImportPanel onClose={vi.fn()} />);
            upload(container);
            await screen.findByText("Second");
            if (currency === "USD") {
                expect(
                    screen.queryByRole("button", { name: "Set account for all rows" }),
                ).toBeNull();
                return;
            }
            await user.click(screen.getByRole("button", { name: "Set account for all rows" }));
            expect(await screen.findByRole("option", { name: "Card" })).toBeVisible();
            expect(screen.queryByRole("option", { name: "Cash" })).toBeNull();
        },
    );

    it("assigns one account to all rows and checks duplicates in one request", async () => {
        const rows = [
            { date: "2026-07-03", description: "Shop", amount: -500, accountId: null },
            { date: "2026-07-04", description: "Cafe", amount: -300, accountId: 1, card: "*0012" },
        ];
        vi.spyOn(api, "importPreview").mockResolvedValue({ rows, errors: [] });
        const dups = vi.spyOn(api, "importDuplicates").mockResolvedValue({
            duplicates: [true, false],
            predictions: [
                { categoryId: null, comment: "" },
                { categoryId: 2, comment: "New prediction" },
            ],
        });
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockResolvedValue({ inserted: 1 });
        const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await user.click(await screen.findByRole("button", { name: "Set account for all rows" }));
        await user.click(await screen.findByRole("option", { name: "Cash" }));
        expect(dups).toHaveBeenCalledTimes(1);
        expect(dups).toHaveBeenCalledWith(rows.map((row) => ({ ...row, accountId: 2 })));
        await user.click(await screen.findByRole("button", { name: "Import 1" }));
        expect(commit).toHaveBeenCalledWith([
            {
                ...rows[0],
                accountId: 2,
                duplicate: true,
                categoryId: null,
                predictedCategoryId: null,
                comment: "",
            },
            {
                ...rows[1],
                accountId: 2,
                duplicate: false,
                categoryId: 2,
                predictedCategoryId: 2,
                comment: "New prediction",
            },
        ]);
    });

    it("blocks import until every row has an account and re-checks duplicates on change", async () => {
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop",
                    amount: -500,
                    accountId: null,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const dups = vi.spyOn(api, "importDuplicates").mockResolvedValue({
            duplicates: [false],
            predictions: [{ categoryId: 2, comment: "On cash" }],
        });
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockResolvedValue({ inserted: 1 });
        const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);

        upload(container);
        await screen.findByText("Shop");
        expect(screen.getByText("1 need an account")).toBeInTheDocument();
        expect(screen.getByText(/Choose an account for every unassigned row/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Import 1" })).toBeDisabled();
        expect(screen.getByText("—")).toBeInTheDocument();

        const accountSelect = screen.getByRole("button", { name: "Choose account" });
        await user.click(accountSelect);
        await user.click(await screen.findByRole("option", { name: "Cash" }));
        await waitFor(() =>
            expect(dups).toHaveBeenCalledWith([
                expect.objectContaining({ accountId: 2, description: "Shop" }),
            ]),
        );
        await waitFor(() =>
            expect(screen.queryByText("1 need an account")).not.toBeInTheDocument(),
        );

        const importButton = screen.getByRole("button", { name: "Import 1" });
        await waitFor(() => expect(importButton).toBeEnabled());
        expect(screen.getByText(/On cash/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Groceries" })).toBeInTheDocument();
        fireEvent.click(importButton);
        await waitFor(() => expect(commit).toHaveBeenCalled());
    });

    it.each([
        ["Rent", 3],
        ["Uncategorized", null],
    ] as const)(
        "keeps a manual %s override instead of the new account's prediction",
        async (choice, categoryId) => {
            seed({
                accounts,
                groups: [
                    { id: 2, kind: "expense" },
                    { id: 3, kind: "goal" },
                ],
                categories: [
                    { id: 3, groupId: 2, name: "Rent" },
                    { id: 4, groupId: 3, name: "Camera" },
                ],
            });
            const row = {
                date: "2026-07-03",
                description: "Shop",
                amount: -500,
                accountId: 1,
                categoryId: 4,
                predictedCategoryId: 4,
                comment: "Goal comment",
            };
            vi.spyOn(api, "importPreview").mockResolvedValue({ rows: [row], errors: [] });
            vi.spyOn(api, "importDuplicates").mockResolvedValue({
                duplicates: [false],
                predictions: [{ categoryId: 4, comment: "Other account" }],
            });
            const commit = vi
                .spyOn(useStore.getState(), "commitImport")
                .mockResolvedValue({ inserted: 1 });
            const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);
            upload(container);
            expect(await screen.findByText(/Goal comment/)).toBeInTheDocument();
            await user.click(screen.getByRole("button", { name: "Camera" }));
            expect(await screen.findByRole("option", { name: "Camera" })).toBeInTheDocument();
            await user.click(screen.getByRole("option", { name: choice }));
            await user.click(screen.getByRole("button", { name: "Card" }));
            await user.click(await screen.findByRole("option", { name: "Cash" }));
            expect(screen.queryByText(/Goal comment|Other account/)).not.toBeInTheDocument();
            await user.click(screen.getByRole("button", { name: "Import 1" }));
            expect(commit).toHaveBeenCalledWith([
                expect.objectContaining({
                    accountId: 2,
                    categoryManual: true,
                    categoryId,
                    comment: "",
                }),
            ]);
        },
    );

    it("requires a fresh review after a stale comment conflict", async () => {
        const row = {
            date: "2026-07-03",
            description: "Shop",
            amount: -500,
            accountId: 1,
            categoryId: 2,
            predictedCategoryId: 2,
            comment: "Old comment",
        };
        vi.spyOn(api, "importPreview").mockResolvedValue({ rows: [row], errors: [] });
        vi.spyOn(api, "importDuplicates").mockResolvedValue({
            duplicates: [false],
            predictions: [{ categoryId: 2, comment: "Changed comment" }],
        });
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockRejectedValueOnce(new ApiConflict("Changed"))
            .mockResolvedValueOnce({ inserted: 1 });
        const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await user.click(await screen.findByRole("button", { name: "Import 1" }));
        expect(screen.getByRole("button", { name: "Import 1" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Refresh preview" }));
        expect(await screen.findByText(/Changed comment/)).toBeInTheDocument();
        expect(commit).toHaveBeenCalledTimes(1);
        await user.click(screen.getByRole("button", { name: "Import 1" }));
        expect(commit).toHaveBeenLastCalledWith([
            expect.objectContaining({ comment: "Changed comment" }),
        ]);
    });

    it("lets the user change a row's category", async () => {
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop",
                    amount: -500,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await screen.findByText("Shop");

        const categorySelect = screen.getByRole("button", { name: "Uncategorized" });
        await user.click(categorySelect);
        const groceries = await screen.findByRole("option", { name: "Groceries" });
        expect(screen.queryByRole("option", { name: "Salary" })).toBeNull();
        await user.click(groceries);
        expect(screen.getByRole("button", { name: "Groceries" })).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Groceries" }));
        await user.click(await screen.findByRole("option", { name: "Uncategorized" }));
        expect(screen.getByRole("button", { name: "Uncategorized" })).toBeInTheDocument();
    });

    it("offers only income categories for positive amounts", async () => {
        seed({
            accounts,
            transactions: [
                {
                    id: 7,
                    date: "2026-07-01",
                    description: "Shop",
                    amount: -100_00,
                },
            ],
        });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop refund",
                    amount: 24_00,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await screen.findByText("Shop refund");
        expect(screen.getByText("looks like a refund of Shop")).toBeInTheDocument();

        await user.click(screen.getByRole("button", { name: "Uncategorized" }));
        expect(await screen.findByRole("option", { name: "Salary" })).toBeInTheDocument();
        expect(screen.queryByRole("option", { name: "Groceries" })).not.toBeInTheDocument();
    });

    it("withholds refund hints until older credits have loaded", async () => {
        const snapshot = seed({
            accounts,
            transactions: [{ id: 7, date: "2026-07-01", description: "Shop", amount: -10000 }],
        });
        useStore.setState({ snapshot: { ...snapshot, transactionsTotal: 2 } });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop refund",
                    amount: 2400,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await screen.findByText("Shop refund");
        expect(screen.queryByText(/looks like a refund of/i)).not.toBeInTheDocument();
        useStore.setState({ snapshot: { ...snapshot, transactionsTotal: 1 } });
        expect(await screen.findByText("looks like a refund of Shop")).toBeInTheDocument();
    });

    it.each([
        ["no merchant", { description: "123" }, { description: "REFUND 456" }, false],
        ["an exact refund", { amount: -2400 }, {}, true],
        ["over capacity", { amount: -2399 }, {}, false],
        ["missing statement currency with matching accounts", {}, { currency: "" }, true],
        ["zero purchase", { amount: 0 }, {}, false],
        ["other credit", { amount: 2400 }, {}, false],
        ["zero statement row", {}, { amount: 0 }, false],
        ["debit statement row", {}, { amount: -2400 }, false],
        ["same day", {}, {}, true],
        ["earlier refund", {}, { date: "2026-06-30" }, false],
        ["duplicate", {}, { duplicate: true }, false],
        ["other currency", {}, { accountId: 2 }, false],
        ["unassigned account", {}, { accountId: null }, true],
        ["transfer", { transferId: "linked" }, {}, false],
        ["hidden credit", { refundIds: Array.of(8), refundAmounts: { 8: 9000 } }, {}, false],
    ] as const)("checks import refund eligibility: %s", async (_, purchase, credit, eligible) => {
        seed({
            accounts: [accounts[0]!, { ...accounts[1]!, currency: "USD" }],
            transactions: [
                {
                    id: 7,
                    accountId: 1,
                    date: "2026-07-01",
                    description: "Shop",
                    amount: -10000,
                    ...purchase,
                },
            ],
        });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-01",
                    card: "",
                    description: "Shop refund",
                    amount: 2400,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                    ...credit,
                },
            ],
            errors: [],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await screen.findByText("description" in credit ? credit.description : "Shop refund");
        expect(screen.queryByText(/looks like a refund of/i) !== null).toBe(eligible);
    });

    it("does not overbook a purchase across import refund hints", async () => {
        seed({
            accounts,
            transactions: [
                { id: 7, date: "2026-07-01", description: "Shop", amount: -100_00 },
                {
                    id: 8,
                    date: "2026-07-02",
                    description: "Shop refund",
                    amount: 80_00,
                    refundOfId: 7,
                },
            ],
        });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop refund",
                    amount: 15_00,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
                {
                    date: "2026-07-04",
                    card: "",
                    description: "Shop refund",
                    amount: 15_00,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);

        upload(container);
        await screen.findAllByText("Shop refund");

        expect(screen.getAllByText("looks like a refund of Shop")).toHaveLength(1);
    });

    it("does not suggest a split purchase as an import refund", async () => {
        seed({
            accounts,
            transactions: [
                {
                    id: 7,
                    date: "2026-07-01",
                    description: "Shop",
                    amount: -100_00,
                    splits: [{ id: 1, amount: -100_00, categoryId: 2, comment: "" }],
                },
            ],
        });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop refund",
                    amount: 24_00,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);

        upload(container);
        await screen.findByText("Shop refund");

        expect(screen.queryByText(/looks like a refund of/i)).not.toBeInTheDocument();
    });

    it("renders unparsed lines and their per-line detail", async () => {
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop",
                    amount: -1,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: Array.from({ length: 6 }, (_, i) => ({ line: i + 4, error: "bad date" })),
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        expect(await screen.findByText("6 unparsed lines")).toBeInTheDocument();
        expect(screen.getByText("line 4: bad date")).toBeInTheDocument();
        expect(screen.getByText("line 8: bad date")).toBeInTheDocument();
        expect(screen.queryByText("line 9: bad date")).toBeNull();
    });

    it("keeps the previous file name and rows together if replacement fails", async () => {
        vi.spyOn(api, "importPreview")
            .mockResolvedValueOnce({
                rows: [{ date: "2026-07-01", amount: 100, description: "First", accountId: 1 }],
                errors: [],
            })
            .mockRejectedValueOnce(new Error("bad CSV"));
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container, csv("first.csv"));
        await screen.findByText("First");
        upload(container, csv("broken.csv"));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Preview failed" }),
            ),
        );
        expect(screen.getByText("first.csv")).toBeInTheDocument();
        expect(screen.getByText("First")).toBeInTheDocument();
    });

    it("ignores a slow preview after a newer CSV has loaded", async () => {
        let finish!: (value: Awaited<ReturnType<typeof api.importPreview>>) => void;
        const preview = vi
            .spyOn(api, "importPreview")
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finish = resolve;
                }),
            )
            .mockResolvedValueOnce({
                rows: [{ date: "2026-07-01", amount: 100, description: "Second", accountId: 1 }],
                errors: [],
            });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container, csv("first.csv"));
        await waitFor(() => expect(preview).toHaveBeenCalledOnce());
        upload(container, csv("second.csv"));
        await screen.findByText("Second");
        await act(async () => finish({ rows: [], errors: [] }));
        expect(screen.getByText("second.csv")).toBeInTheDocument();
        expect(screen.getByText("Second")).toBeInTheDocument();
    });

    it("reports a preview failure with a toast and keeps the empty state", async () => {
        vi.spyOn(api, "importPreview").mockRejectedValue(new Error("bad csv"));
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Preview failed" }),
            ),
        );
        expect(screen.getByText(/Upload a bank CSV\./)).toBeInTheDocument();
    });

    it("reports a file that cannot be read", async () => {
        const notify = vi.spyOn(useStore.getState(), "notify");
        const preview = vi.spyOn(api, "importPreview");
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container, new File([], "empty.csv"));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Could not read the file" }),
            ),
        );
        expect(preview).not.toHaveBeenCalled();
    });

    it("ignores an empty file selection", () => {
        const preview = vi.spyOn(api, "importPreview");
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        fireEvent.change(container.querySelector<HTMLElement>('input[type="file"]')!, {
            target: { files: [] },
        });
        expect(preview).not.toHaveBeenCalled();
    });

    it.each(["USD", ""])("blocks invalid statement currency %s before commit", async (currency) => {
        seed({ accounts: accounts.map((a) => ({ ...a, currency: "RUB" })) });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                { date: "2026-07-03", description: "Shop", amount: -500, accountId: 1, currency },
            ],
            errors: [],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await screen.findByText("Check missing or mismatched statement currencies");
        expect(screen.getByRole("button", { name: "Import 1" })).toBeDisabled();
    });

    it("reports a duplicate-check failure with a toast", async () => {
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop",
                    amount: -500,
                    accountId: 1,
                    categoryId: null,
                    duplicate: true,
                },
            ],
            errors: [],
        });
        vi.spyOn(api, "importDuplicates")
            .mockRejectedValueOnce(new Error("offline"))
            .mockResolvedValueOnce({
                duplicates: [false],
                predictions: [{ categoryId: null, comment: "" }],
            });
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { container, user } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        await screen.findByText("Shop");
        await user.click(screen.getByRole("button", { name: "Card" }));
        await user.click(await screen.findByRole("option", { name: "Cash" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Could not refresh preview" }),
            ),
        );
        expect(screen.getByRole("button", { name: "Import 1" })).toBeDisabled();
        expect(screen.getByRole("button", { name: "Refresh preview" })).toBeEnabled();
        expect(screen.queryByText("1 duplicates skipped")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Cash" }));
        await user.click(await screen.findByRole("option", { name: "Card" }));
        expect(await screen.findByText("0 duplicates skipped")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Import 1" })).toBeEnabled();
    });

    it("reports a commit failure with a toast and stays open", async () => {
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop",
                    amount: -500,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        vi.spyOn(useStore.getState(), "commitImport").mockRejectedValue(new Error("boom"));
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn();
        const { container } = renderUI(<ImportPanel onClose={close} />);
        upload(container);
        await screen.findByText("Shop");
        fireEvent.click(screen.getByRole("button", { name: "Import 1" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Import failed" }),
            ),
        );
        expect(close).not.toHaveBeenCalled();
        expect(screen.getByRole("button", { name: "Import 1" })).toBeEnabled();
    });

    it("closes without importing when Cancel is clicked", async () => {
        const close = vi.fn();
        const { user } = renderUI(<ImportPanel onClose={close} />);
        await user.click(screen.getByRole("button", { name: "Cancel" }));
        expect(close).toHaveBeenCalled();
    });

    it("lets the user pick another CSV after a first upload", async () => {
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Shop",
                    amount: -1,
                    accountId: 1,
                    categoryId: null,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container, csv("first.csv"));
        await screen.findByText("first.csv");
        expect(screen.getByRole("button", { name: "Choose another CSV" })).toBeInTheDocument();
    });
    const shop = { date: "2026-07-03", description: "Shop", amount: -125, accountId: 1 };
    function review(rows: ImportRow[]) {
        vi.spyOn(api, "importPreview").mockResolvedValue({ rows, errors: [] });
        const close = vi.fn();
        const view = renderUI(<ImportPanel onClose={close} />);
        upload(view.container);
        return { ...view, close };
    }

    it("only offers a single CSV and cannot commit before preview", () => {
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        const input = container.querySelector('input[type="file"]');
        expect(input).toHaveAttribute("accept", ".csv,text/csv");
        expect(input).not.toHaveAttribute("multiple");
        expect(screen.getByRole("button", { name: "Import 0" })).toBeDisabled();
        expect(screen.getByText(/UTF-8 or windows-1251/)).toBeVisible();
    });

    it("sends BOM-free UTF-8 with original quoted fields and line endings", async () => {
        const preview = vi
            .spyOn(api, "importPreview")
            .mockResolvedValue({ rows: [shop], errors: [] });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container, new File(['\uFEFFДата;"A;B"\r\n'], "bank.csv"));
        expect(await screen.findByText("bank.csv")).toBeVisible();
        expect(preview).toHaveBeenCalledExactlyOnceWith('Дата;"A;B"\r\n');
        expect(screen.getByText("Shop")).toBeVisible();
        expect(screen.getByRole("button", { name: "Import 1" })).toBeEnabled();
    });

    it("passes legacy Cyrillic bytes to preview as decoded text", async () => {
        const preview = vi.spyOn(api, "importPreview").mockResolvedValue({ rows: [], errors: [] });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container, new File([new Uint8Array([0xcc, 0xe5, 0xf2, 0xf0, 0xee])], "legacy.csv"));
        expect(await screen.findByText("legacy.csv")).toBeVisible();
        expect(preview).toHaveBeenCalledExactlyOnceWith("Метро");
        expect(screen.getByText("0 new")).toBeVisible();
        expect(screen.getByRole("button", { name: "Import 0" })).toBeDisabled();
    });

    it("rejects oversized uploads before reading or requesting preview", async () => {
        const file = csv();
        Object.defineProperty(file, "size", { value: 5000001 });
        const read = vi.spyOn(file, "arrayBuffer");
        const notify = vi.spyOn(useStore.getState(), "notify");
        const preview = vi.spyOn(api, "importPreview");
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container, file);
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ content: expect.stringContaining("5 MB") }),
            ),
        );
        expect(read).not.toHaveBeenCalled();
        expect(preview).not.toHaveBeenCalled();
        expect(screen.getByRole("button", { name: "Upload bank CSV" })).toBeEnabled();
    });

    it("allows retry after the browser loses access to the selected file", async () => {
        const file = csv("locked.csv");
        vi.spyOn(file, "arrayBuffer").mockRejectedValue(new Error("access denied"));
        const preview = vi
            .spyOn(api, "importPreview")
            .mockResolvedValue({ rows: [shop], errors: [] });
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container, file);
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ content: expect.stringContaining("access denied") }),
            ),
        );
        expect(preview).not.toHaveBeenCalled();
        upload(container, csv("retry.csv"));
        expect(await screen.findByText("retry.csv")).toBeVisible();
        expect(screen.queryByText("locked.csv")).not.toBeInTheDocument();
    });

    it("submits even a duplicate-only preview for authoritative deduplication", async () => {
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockResolvedValue({ inserted: 0 });
        const notify = vi.spyOn(useStore.getState(), "notify");
        const row = { ...shop, duplicate: true };
        const { close, user } = review([row]);
        expect(await screen.findByText("1 duplicates skipped")).toBeVisible();
        expect(screen.getByText("0 new")).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Import 0" }));
        expect(commit).toHaveBeenCalledExactlyOnceWith([row]);
        expect(notify).toHaveBeenCalledWith({ title: "Imported 0 transactions", theme: "success" });
        expect(close).toHaveBeenCalledOnce();
    });

    it("requires routing even if a different row already has an account", async () => {
        review([shop, { ...shop, description: "Other", accountId: null }]);
        expect(await screen.findByText("1 need an account")).toBeVisible();
        expect(screen.getByText("2 new")).toBeVisible();
        expect(screen.getByRole("button", { name: "Import 2" })).toBeDisabled();
        expect(screen.getByText(/Choose an account for every/)).toBeVisible();
    });

    it("does not offer bulk assignment across statement currencies", async () => {
        review([
            { ...shop, currency: "USD", accountId: null },
            { ...shop, currency: "RUB", accountId: null },
        ]);
        expect(await screen.findByText("2 need an account")).toBeVisible();
        expect(screen.queryByText("Set account for all rows")).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Import 2" })).toBeDisabled();
    });

    it("commits equal purchases with separate account routing in preview order", async () => {
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockResolvedValue({ inserted: 2 });
        const { close, user } = review([shop, { ...shop, accountId: 2 }]);
        expect(await screen.findByText("2 new")).toBeVisible();
        expect(screen.getAllByText("Shop")).toHaveLength(2);
        await user.click(screen.getByRole("button", { name: "Import 2" }));
        expect(commit).toHaveBeenCalledExactlyOnceWith([
            expect.objectContaining(shop),
            expect.objectContaining({ ...shop, accountId: 2 }),
        ]);
        expect(close).toHaveBeenCalledOnce();
    });

    it("can cancel a populated review without writing or rechecking rows", async () => {
        const commit = vi.spyOn(useStore.getState(), "commitImport");
        const check = vi.spyOn(api, "importDuplicates");
        const { close, user } = review([shop]);
        expect(await screen.findByText("Shop")).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Cancel" }));
        expect(close).toHaveBeenCalledOnce();
        expect(commit).not.toHaveBeenCalled();
        expect(check).not.toHaveBeenCalled();
    });
});
