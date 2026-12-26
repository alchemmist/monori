import { act } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RefundDialog from "./RefundDialog.jsx";
import { renderUI, resetStore, screen, seed, tx, waitFor } from "../test/render.jsx";
import { api, ApiConflict } from "../api.js";
import { useStore } from "../store.js";

const refund = tx(2, { amount: 2400, description: "Shop refund", refundOfId: null });
const purchase = tx(1, { amount: -10000, description: "Shop" });

describe("RefundDialog", () => {
    beforeEach(() => {
        resetStore();
        seed({ transactions: [purchase, refund] });
    });

    it.each([null, 1])(
        "identifies the refund before choosing a purchase (link %s)",
        async (refundOfId) => {
            vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([purchase]);
            renderUI(<RefundDialog transaction={{ ...refund, refundOfId }} onClose={vi.fn()} />);
            expect(screen.getByText("05.03.2026 · Shop refund · 24 ₽")).toBeInTheDocument();
            await waitFor(() => expect(useStore.getState().refundSuggestions).toHaveBeenCalled());
        },
    );

    it("identifies a refund without a description", async () => {
        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([]);
        renderUI(<RefundDialog transaction={{ ...refund, description: "" }} onClose={vi.fn()} />);
        expect(screen.getByText("05.03.2026 · no description · 24 ₽")).toBeInTheDocument();
        await waitFor(() => expect(useStore.getState().refundSuggestions).toHaveBeenCalled());
    });

    it.each([null, "offline"])(
        "links the selected income part and refreshes (error: %s)",
        async (error) => {
            window.history.replaceState({}, "", "/");
            const suggestions = vi
                .spyOn(api, "refundSuggestions")
                .mockResolvedValue({ rows: [purchase] });
            const link = vi
                .spyOn(api, "linkRefund")
                .mockResolvedValue({ refundOfId: 1, categoryId: null });
            const splits = [
                { id: 8, uid: "salary", categoryId: 4, amount: 2000, comment: "Salary" },
                { id: 9, uid: "return", categoryId: 4, amount: 400, comment: "Return" },
            ];
            seed({ transactions: [purchase, { ...refund, splits }] });
            const store = useStore.getState();
            const load = vi.spyOn(store, "load").mockResolvedValue(error);
            const notify = vi.spyOn(store, "notify");
            const { user } = renderUI(
                <RefundDialog transaction={{ ...refund, splits }} onClose={vi.fn()} />,
            );
            await user.click(screen.getByRole("button", { name: /original purchase/i }));
            await user.click(await screen.findByRole("option", { name: /Shop/ }));
            expect(screen.getByRole("button", { name: "Link refund" })).toBeEnabled();
            await user.click(screen.getByRole("button", { name: /refund part/i }));
            await user.click(await screen.findByRole("option", { name: /Return/ }));
            expect(suggestions).toHaveBeenLastCalledWith(2, false, "return");
            expect(screen.getByRole("button", { name: "Link refund" })).toBeDisabled();
            await user.click(screen.getByRole("button", { name: /original purchase/i }));
            await user.click(await screen.findByRole("option", { name: /Shop/ }));
            await user.click(screen.getByRole("button", { name: "Link refund" }));
            await waitFor(() => expect(link).toHaveBeenCalledWith(2, 1, undefined, splits[1]));
            expect(load).toHaveBeenCalledWith({ preserveView: true });
            if (error !== null)
                expect(notify).toHaveBeenCalledWith({
                    title: "Refund saved. Reload to refresh transactions.",
                    content: error,
                    theme: "danger",
                });
            else expect(notify).toHaveBeenCalledTimes(1);
        },
    );

    it.each(["suggestions", "link"])("refreshes a stale split on %s conflict", async (step) => {
        const splits = [
            { id: 8, uid: "salary", categoryId: 4, amount: 2000, comment: "Salary" },
            { id: 9, uid: "return", categoryId: 4, amount: 400, comment: "Return" },
        ];
        const store = useStore.getState();
        const load = vi.spyOn(store, "load").mockResolvedValue(null);
        const suggestions = vi.spyOn(store, "refundSuggestions").mockResolvedValue([purchase]);
        if (step === "suggestions") suggestions.mockRejectedValue(new ApiConflict());
        else vi.spyOn(store, "linkRefund").mockRejectedValue(new ApiConflict());
        const close = vi.fn();
        const { user } = renderUI(
            <RefundDialog transaction={{ ...refund, splits }} onClose={close} />,
        );
        if (step === "link") {
            await user.click(screen.getByRole("button", { name: /original purchase/i }));
            await user.click(await screen.findByRole("option", { name: /Shop/ }));
            await user.click(screen.getByRole("button", { name: "Link refund" }));
        }
        await waitFor(() => expect(load).toHaveBeenCalledWith({ preserveView: true }));
        expect(close).toHaveBeenCalledOnce();
    });

    it.each(["success", "failure"])(
        "ignores a late %s for the previous refund part",
        async (result) => {
            const splits = [
                { id: 8, uid: "salary", categoryId: 1, amount: 2000, comment: "First" },
                { id: 9, uid: "return", categoryId: 2, amount: 400, comment: "Second" },
            ];
            let resolve!: (rows: (typeof purchase)[]) => void;
            let reject!: (error: Error) => void;
            const pending = new Promise<(typeof purchase)[]>((ok, fail) => {
                resolve = ok;
                reject = fail;
            });
            vi.spyOn(useStore.getState(), "refundSuggestions")
                .mockReturnValueOnce(pending)
                .mockResolvedValueOnce([purchase]);
            const notify = vi.spyOn(useStore.getState(), "notify");
            const { user } = renderUI(
                <RefundDialog transaction={{ ...refund, splits }} onClose={vi.fn()} />,
            );
            expect(
                screen.getByRole("button", { name: /Show all eligible purchases/ }),
            ).toBeDisabled();
            await user.click(screen.getByRole("button", { name: /refund part/i }));
            await user.click(
                await screen.findByRole("option", { name: /#2 · Groceries · Second/ }),
            );
            expect(screen.getByText(/leaves 20 ₽/)).toBeInTheDocument();
            await waitFor(() =>
                expect(
                    screen.getByRole("button", { name: /Show all eligible purchases/ }),
                ).toBeEnabled(),
            );
            await act(async () => {
                if (result === "success") resolve([]);
                else reject(new Error("stale"));
            });
            expect(notify).not.toHaveBeenCalled();
            await user.click(screen.getByRole("button", { name: /original purchase/i }));
            expect(await screen.findByRole("option", { name: /Shop/ })).toBeVisible();
        },
    );

    it("keeps loading until the current part finishes even if the previous part resolves first", async () => {
        const splits = [
            { id: 8, uid: "salary", categoryId: 1, amount: 2000, comment: "First" },
            { id: 9, uid: "return", categoryId: 2, amount: 400, comment: "Second" },
        ];
        let first!: () => void;
        let second!: () => void;
        vi.spyOn(useStore.getState(), "refundSuggestions")
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    first = () => resolve([]);
                }),
            )
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    second = () => resolve([purchase]);
                }),
            );
        const { user } = renderUI(
            <RefundDialog transaction={{ ...refund, splits }} onClose={vi.fn()} />,
        );
        await user.click(screen.getByRole("button", { name: /refund part/i }));
        await user.click(await screen.findByRole("option", { name: /#2 · Groceries · Second/ }));
        const all = screen.getByRole("button", { name: "Show all eligible purchases" });
        await act(async () => first());
        expect(all).toBeDisabled();
        await act(async () => second());
        expect(all).toBeEnabled();
    });

    it("prevents resubmission while saving and allows a retry after failure", async () => {
        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([purchase]);
        let reject!: (error: Error) => void;
        const pending = new Promise<void>((_, fail) => {
            reject = fail;
        });
        const link = vi
            .spyOn(useStore.getState(), "linkRefund")
            .mockReturnValueOnce(pending)
            .mockResolvedValueOnce();
        const close = vi.fn();
        const { user } = renderUI(<RefundDialog transaction={refund} onClose={close} />);
        const apply = screen.getByRole("button", { name: "Link refund" });
        expect(apply).toBeDisabled();
        await user.click(screen.getByRole("button", { name: /original purchase/i }));
        await user.click(await screen.findByRole("option", { name: /Shop/ }));
        await user.click(apply);
        expect(apply).toBeDisabled();
        await act(async () => reject(new Error("offline")));
        expect(apply).toBeEnabled();
        expect(close).not.toHaveBeenCalled();
        await user.click(apply);
        expect(link).toHaveBeenCalledTimes(2);
        expect(close).toHaveBeenCalledOnce();
    });

    it("loads a suggestion, links it and closes", async () => {
        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([
            { ...purchase, currency: "EUR" },
        ]);
        const link = vi.spyOn(useStore.getState(), "linkRefund").mockResolvedValue();
        const notify = vi.spyOn(useStore.getState(), "notify");
        const close = vi.fn();
        const { user } = renderUI(
            <RefundDialog transaction={{ ...refund, currency: "EUR" }} onClose={close} />,
        );
        expect(screen.getByText(/Shop refund/)).toHaveTextContent("24 €");
        await user.click(screen.getByRole("button", { name: /original purchase/i }));
        await user.click(await screen.findByRole("option", { name: /Shop · 100 €/ }));
        await user.click(screen.getByRole("button", { name: "Link refund" }));

        await waitFor(() => expect(link).toHaveBeenCalledWith(2, 1));
        expect(notify).toHaveBeenCalledWith({ title: "Refund linked", theme: "success" });
        expect(close).toHaveBeenCalledOnce();
    });

    it("sends the selected allocation UID rather than the parent or sort position", async () => {
        window.history.replaceState({}, "", "/");
        const receipt = {
            ...purchase,
            splits: [
                { id: 8, categoryId: 4, amount: -6000, comment: "Paperback" },
                { id: 9, uid: "food", categoryId: 5, amount: -4000, comment: "Groceries" },
            ],
        };
        seed({ transactions: [receipt, refund] });
        vi.spyOn(api, "refundSuggestions").mockResolvedValue({ rows: [receipt] });
        const link = vi
            .spyOn(api, "linkRefund")
            .mockResolvedValue({ refundOfId: 1, refundPartId: "food", categoryId: 5 });
        const { user } = renderUI(<RefundDialog transaction={refund} onClose={vi.fn()} />);
        await user.click(screen.getByRole("button", { name: /original purchase/i }));
        await user.click(await screen.findByRole("option", { name: /Groceries/ }));
        await user.click(screen.getByRole("button", { name: "Link refund" }));
        await waitFor(() => expect(link).toHaveBeenCalledWith(2, 1, "food"));
        expect(useStore.getState().snapshot?.transactions.find((t) => t.id === 2)).toMatchObject({
            refundOfId: 1,
            refundPartId: "food",
            categoryId: 5,
        });
    });

    it("searches beyond suggestions and links a purchase missing from the snapshot", async () => {
        window.history.replaceState({}, "", "/");
        const adjustment = { ...refund, amount: 400, description: "Card adjustment" };
        const ozon = { ...purchase, amount: -1000, description: "OZON" };
        seed({ transactions: [adjustment] });
        const suggestions = vi
            .spyOn(api, "refundSuggestions")
            .mockResolvedValueOnce({ rows: [] })
            .mockResolvedValueOnce({ rows: [ozon] });
        const link = vi
            .spyOn(api, "linkRefund")
            .mockResolvedValue({ refundOfId: 1, categoryId: null });
        const close = vi.fn();
        const { user } = renderUI(<RefundDialog transaction={adjustment} onClose={close} />);

        await waitFor(() => expect(suggestions).toHaveBeenCalled());
        await user.click(screen.getByRole("button", { name: "Show all eligible purchases" }));
        await user.click(screen.getByRole("button", { name: /original purchase/i }));
        await user.type(screen.getByPlaceholderText("Search"), "OZON");
        await user.click(await screen.findByRole("option", { name: /OZON/ }));
        await user.click(screen.getByRole("button", { name: "Link refund" }));

        await waitFor(() => expect(link).toHaveBeenCalledWith(2, 1));
        expect(suggestions).toHaveBeenLastCalledWith(2, true);
        expect(close).toHaveBeenCalledOnce();
    });

    it("recovers after loading all eligible purchases fails", async () => {
        const suggestions = vi
            .spyOn(useStore.getState(), "refundSuggestions")
            .mockResolvedValueOnce([])
            .mockRejectedValueOnce(new Error("offline"))
            .mockResolvedValueOnce([])
            .mockResolvedValueOnce([purchase]);
        const notify = vi.spyOn(useStore.getState(), "notify");
        const link = vi.spyOn(useStore.getState(), "linkRefund").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(<RefundDialog transaction={refund} onClose={close} />);

        const showAll = screen.getByRole("button", { name: "Show all eligible purchases" });
        await waitFor(() => expect(showAll).toBeEnabled());
        await user.click(showAll);
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith({
                title: "Failed to load eligible purchases",
                theme: "danger",
                content: "Error: offline",
            }),
        );
        expect(close).not.toHaveBeenCalled();
        expect(screen.getByRole("button", { name: "Link refund" })).toBeDisabled();

        const showSuggestions = screen.getByRole("button", { name: "Show suggestions" });
        await waitFor(() => expect(showSuggestions).toBeEnabled());
        await user.click(showSuggestions);
        const retry = screen.getByRole("button", { name: "Show all eligible purchases" });
        await waitFor(() => expect(retry).toBeEnabled());
        await user.click(retry);
        await user.click(screen.getByRole("button", { name: /original purchase/i }));
        await user.click(await screen.findByRole("option", { name: /Shop/ }));
        await user.click(screen.getByRole("button", { name: "Link refund" }));

        await waitFor(() => expect(link).toHaveBeenCalledWith(2, 1));
        expect(suggestions).toHaveBeenLastCalledWith(2, true);
        expect(close).toHaveBeenCalledOnce();
    });

    it("restores the exact allocation, including its category, comment and positive amount", async () => {
        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([
            {
                ...purchase,
                splits: [
                    { id: 8, uid: "part", categoryId: 2, amount: -3500, comment: "fruit" },
                    { id: 9, categoryId: 88, comment: "", amount: -6500 },
                ],
            },
        ]);
        const { user } = renderUI(
            <RefundDialog
                transaction={{ ...refund, refundOfId: 1, refundPartId: "part" }}
                onClose={vi.fn()}
            />,
        );
        const selected = await screen.findByRole("button", {
            name: /original purchase.*Shop · Groceries · fruit · 35 ₽/i,
        });
        await user.click(selected);
        expect(
            await screen.findByRole("option", { name: /Shop · 88 · #9 · 65 ₽/ }),
        ).toBeInTheDocument();
    });

    it("shows a positive purchase amount and no initial choice for an empty split list", async () => {
        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([
            { ...purchase, splits: [] },
        ]);
        const { user } = renderUI(<RefundDialog transaction={refund} onClose={vi.fn()} />);
        expect(screen.getByRole("button", { name: "Link refund" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: /original purchase/i }));
        expect(await screen.findByRole("option", { name: /Shop · 100 ₽/ })).toBeVisible();
    });

    it("keeps allocation identifiers visible while the ledger is reloading", async () => {
        useStore.setState({ snapshot: null });
        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([
            {
                ...purchase,
                splits: [{ id: 7, uid: "retained", categoryId: 4, amount: -10000, comment: "" }],
            },
        ]);
        const { user } = renderUI(<RefundDialog transaction={refund} onClose={vi.fn()} />);
        await user.click(screen.getByRole("button", { name: /original purchase/i }));
        expect(await screen.findByRole("option", { name: /Shop · 4 · #7 · 100 ₽/ })).toBeVisible();
    });
    it("starts with the existing original selected", async () => {
        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([purchase]);
        renderUI(<RefundDialog transaction={{ ...refund, refundOfId: 1 }} onClose={vi.fn()} />);
        expect(
            await screen.findByRole("button", { name: /original purchase.*Shop/i }),
        ).toBeInTheDocument();
    });

    it("clears the previous purchase when expanding the eligible search", async () => {
        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([purchase]);
        const { user } = renderUI(
            <RefundDialog transaction={{ ...refund, refundOfId: 1 }} onClose={vi.fn()} />,
        );
        const apply = screen.getByRole("button", { name: "Link refund" });
        expect(apply).toBeEnabled();
        await screen.findByRole("button", { name: /original purchase.*Shop/i });
        await user.click(screen.getByRole("button", { name: "Show all eligible purchases" }));
        expect(apply).toBeDisabled();
        expect(screen.getByRole("button", { name: /original purchase/i })).not.toHaveTextContent(
            "Shop",
        );
    });

    it("reports suggestion and link failures", async () => {
        const notify = vi.spyOn(useStore.getState(), "notify");
        vi.spyOn(useStore.getState(), "refundSuggestions").mockRejectedValueOnce(new Error("load"));
        const { unmount } = renderUI(<RefundDialog transaction={refund} onClose={vi.fn()} />);
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({
                    title: "Failed to load refund suggestions",
                }),
            ),
        );
        unmount();

        vi.spyOn(useStore.getState(), "refundSuggestions").mockResolvedValue([purchase]);
        vi.spyOn(useStore.getState(), "linkRefund").mockRejectedValue(new Error("save"));
        const { user } = renderUI(<RefundDialog transaction={refund} onClose={vi.fn()} />);
        await user.click(screen.getByRole("button", { name: /original purchase/i }));
        await user.click(await screen.findByRole("option", { name: /Shop/ }));
        await user.click(screen.getByRole("button", { name: "Link refund" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({
                    title: "Failed to link refund",
                }),
            ),
        );
    });
});
