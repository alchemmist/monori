import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { api, ApiConflict } from "../api.js";
import { useStore } from "../store.js";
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

        const importButton = screen.getByRole("button", { name: "Import 1" });
        expect(importButton).toBeEnabled();
        fireEvent.click(importButton);
        await waitFor(() =>
            expect(commit).toHaveBeenCalledWith([
                expect.objectContaining({ description: "Coffee" }),
            ]),
        );
        await waitFor(() => expect(close).toHaveBeenCalled());
    });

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
        await user.click(await screen.findByRole("option", { name: "Groceries" }));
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
        await screen.findByText("Shop refund");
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
            errors: [{ line: 4, error: "bad date" }],
        });
        const { container } = renderUI(<ImportPanel onClose={vi.fn()} />);
        upload(container);
        expect(await screen.findByText("1 unparsed lines")).toBeInTheDocument();
        expect(screen.getByText("line 4: bad date")).toBeInTheDocument();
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
                    duplicate: false,
                },
            ],
            errors: [],
        });
        vi.spyOn(api, "importDuplicates").mockRejectedValue(new Error("offline"));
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
});
