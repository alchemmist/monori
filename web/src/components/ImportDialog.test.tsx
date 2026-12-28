import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { api } from "../api.js";
import { renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { useStore } from "../store.js";

vi.mock("@mantine/core", async (importOriginal) => {
    const actual = await importOriginal<typeof import("@mantine/core")>();
    return {
        ...actual,
        Modal: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
    };
});

import ImportDialog from "./ImportDialog.jsx";

const clearStorage = () => {
    const storage: unknown = Reflect.get(globalThis, "localStorage");
    if (typeof storage !== "object" || storage === null) return;
    const clear: unknown = Reflect.get(storage, "clear");
    if (typeof clear === "function") Reflect.apply(clear, storage, []);
};

describe("ImportDialog", () => {
    beforeEach(() => {
        resetStore();
        vi.clearAllMocks();
        clearStorage();
        if (!window.visualViewport) {
            Object.defineProperty(window, "visualViewport", {
                configurable: true,
                value: { addEventListener: () => {}, removeEventListener: () => {} },
            });
        }
    });

    it("opens the file picker and previews a positive row with its comment", async () => {
        seed({ accounts: [{ id: 1, name: "Cash", archived: false }] });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "",
                    description: "Refund",
                    amount: 500,
                    comment: "Ticket",
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const { user, container } = renderUI(<ImportDialog onClose={vi.fn()} />);
        const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
        const click = vi.spyOn(input, "click");
        await user.click(screen.getByRole("button", { name: "Upload bank CSV" }));
        expect(click).toHaveBeenCalledOnce();
        const file = new File(["statement"], "bank.csv", { type: "text/csv" });
        Object.assign(file, {
            arrayBuffer: async () => new TextEncoder().encode("statement").buffer,
        });
        await user.upload(input, file);
        expect(await screen.findByText("Comment: Ticket")).toBeInTheDocument();
        expect(screen.getByText("uncategorized")).toBeInTheDocument();
        expect(screen.queryByText(/Remember card/)).toBeNull();
        expect(container.querySelector(".money_pos")).toBeInTheDocument();
    });

    it("routes a statement to its uniquely matching card and imports only fresh rows", async () => {
        seed({
            accounts: [
                { id: 1, name: "Cash", archived: false, cardTails: [] },
                { id: 2, name: "Bank card", archived: false, cardTails: ["2947"] },
            ],
        });
        vi.spyOn(api, "importPreview")
            .mockResolvedValueOnce({
                rows: [
                    {
                        date: "2026-07-03",
                        card: "*2947",
                        description: "Coffee",
                        amount: -45000,
                        categoryId: 2,
                        duplicate: false,
                    },
                ],
                errors: [],
            })
            .mockResolvedValueOnce({
                rows: [
                    {
                        date: "2026-07-03",
                        card: "*2947",
                        description: "Coffee",
                        amount: -45000,
                        categoryId: 2,
                        duplicate: false,
                    },
                    {
                        date: "2026-07-02",
                        card: "*2947",
                        description: "Old",
                        comment: "Not imported",
                        amount: -100,
                        duplicate: true,
                    },
                ],
                errors: [],
            });
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockResolvedValue({ inserted: 1 });
        const close = vi.fn();
        const { user } = renderUI(<ImportDialog onClose={close} />);

        await user.type(screen.getByPlaceholderText(/03\.07\.2026/), "statement");
        await user.click(screen.getByRole("button", { name: "Preview" }));
        await waitFor(() => expect(api.importPreview).toHaveBeenLastCalledWith("statement", 2));
        expect(screen.getByText("1 new")).toBeInTheDocument();
        expect(screen.getByText("1 duplicates skipped")).toBeInTheDocument();
        expect(screen.getByText("Bank card")).toBeInTheDocument();
        const duplicate = screen.getByText("Old").closest("tr");
        const fresh = screen.getByText("Coffee").closest("tr");
        expect(duplicate).toHaveStyle({ opacity: "0.4" });
        expect(fresh).toHaveStyle({ opacity: "1" });
        expect(duplicate).toHaveTextContent("duplicate");
        expect(fresh).toHaveTextContent("Groceries");
        expect(fresh?.querySelector(".money_pos")).toBeNull();
        expect(screen.queryByText(/Comment:/)).toBeNull();
        expect(screen.queryByText(/unparsed lines/)).toBeNull();

        await user.click(screen.getByRole("button", { name: "Import 1" }));
        await waitFor(() =>
            expect(commit).toHaveBeenCalledWith([
                expect.objectContaining({ description: "Coffee" }),
                expect.objectContaining({ description: "Old", duplicate: true }),
            ]),
        );
        await waitFor(() => expect(close).toHaveBeenCalled());
    });

    it("offers to remember an unowned card tail and saves it after importing", async () => {
        seed({ accounts: [{ id: 1, name: "Card", archived: false, cardTails: [] }] });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "*8181",
                    description: "Shop",
                    amount: -1,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        vi.spyOn(useStore.getState(), "commitImport").mockResolvedValue({ inserted: 1 });
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const { user } = renderUI(<ImportDialog onClose={vi.fn()} />);
        await user.type(screen.getByPlaceholderText(/03\.07\.2026/), "statement");
        await user.click(screen.getByRole("button", { name: "Preview" }));
        expect(await screen.findByLabelText("Remember card *8181 for Card")).toBeChecked();
        await user.click(screen.getByRole("button", { name: "Import 1" }));
        await waitFor(() => expect(patch).toHaveBeenCalledWith(1, { cardTails: ["8181"] }));
    });

    it("does not offer to remember a tail that already belongs to an account", async () => {
        seed({
            accounts: [
                { id: 1, name: "Card", archived: false, cardTails: [] },
                { id: 2, name: "Other card", archived: false, cardTails: ["8181"] },
            ],
        });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "*8181",
                    description: "Shop",
                    amount: -1,
                    duplicate: false,
                },
            ],
            errors: [],
        });
        const { user } = renderUI(<ImportDialog onClose={vi.fn()} />);
        await user.type(screen.getByPlaceholderText(/03\.07\.2026/), "statement");
        await user.click(screen.getByRole("button", { name: "Preview" }));
        await screen.findByText("1 new");
        expect(screen.queryByLabelText(/Remember card \*8181/)).not.toBeInTheDocument();
    });

    it("shows parsing errors, allows going back, and does not remember an unchecked tail", async () => {
        seed({ accounts: [{ id: 1, name: "Card", archived: false, cardTails: [] }] });
        vi.spyOn(api, "importPreview").mockResolvedValue({
            rows: [
                {
                    date: "2026-07-03",
                    card: "*8181",
                    description: "Shop",
                    amount: -1,
                    duplicate: false,
                },
            ],
            errors: Array.from({ length: 6 }, (_, i) => ({ line: 4 + i, error: "bad date" })),
        });
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockResolvedValue({ inserted: 1 });
        const patch = vi.spyOn(useStore.getState(), "patchAccount");
        const { user } = renderUI(<ImportDialog onClose={vi.fn()} />);
        await user.type(screen.getByPlaceholderText(/03\.07\.2026/), "statement");
        await user.click(screen.getByRole("button", { name: "Preview" }));
        expect(await screen.findByText("6 unparsed lines")).toBeInTheDocument();
        expect(screen.getAllByText(/bad date/)).toHaveLength(5);
        expect(screen.getByText("line 4: bad date")).toBeInTheDocument();
        await user.click(screen.getByLabelText("Remember card *8181 for Card"));
        await user.click(screen.getByRole("button", { name: "Import 1" }));
        await waitFor(() => expect(commit).toHaveBeenCalled());
        expect(patch).not.toHaveBeenCalled();
    });

    it("reports preview and import errors and clears a preview when account changes", async () => {
        seed({
            accounts: [
                { id: 1, name: "Card", archived: false },
                { id: 2, name: "Cash", archived: false },
            ],
        });
        const notify = vi.spyOn(useStore.getState(), "notify");
        vi.spyOn(api, "importPreview")
            .mockRejectedValueOnce(new Error("bad csv"))
            .mockResolvedValue({
                rows: [{ date: "2026-07-03", description: "Shop", amount: -1, duplicate: false }],
                errors: [],
            });
        const commit = vi
            .spyOn(useStore.getState(), "commitImport")
            .mockRejectedValue(new Error("offline"));
        const { user } = renderUI(<ImportDialog onClose={vi.fn()} />);
        await user.type(screen.getByPlaceholderText(/03\.07\.2026/), "broken");
        await user.click(screen.getByRole("button", { name: "Preview" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Preview failed" }),
            ),
        );
        await user.click(screen.getByRole("button", { name: "Preview" }));
        await screen.findByText("1 new");
        await user.click(screen.getByRole("button", { name: "Card" }));
        await user.click(screen.getByRole("option", { name: "Cash" }));
        expect(screen.queryByText("1 new")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Preview" }));
        await screen.findByText("1 new");
        await user.click(screen.getByRole("button", { name: "Import 1" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Import failed" }),
            ),
        );
        expect(commit).toHaveBeenCalledWith(expect.any(Array));
    });
});
