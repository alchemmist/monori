import { beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { resetStore, seed, setPath, tx } from "./test/render.js";

beforeEach(() => {
    resetStore();
    setPath("/demo");
});

const outgoing = tx(7, { accountId: 1, amount: -500 });
const incoming = tx(8, { accountId: 2, amount: 500 });

it("stores the demo transfer comment on the transfer itself", async () => {
    seed();
    const id = await useStore.getState().createTransfer({
        fromAccountId: 1,
        toAccountId: 2,
        amount: 500,
        date: "2026-03-01",
        comment: "Savings",
    });
    expect(useStore.getState().snapshot?.transfers.find((row) => row.id === id)?.note).toBe(
        "Savings",
    );
});

it("rejects a demo link when the outgoing row is missing", async () => {
    seed({ transactions: [incoming] });
    await expect(useStore.getState().linkTransfer(7, 8)).rejects.toThrow(
        "Choose two different accounts",
    );
});

it("leaves unrelated transactions untouched when linking demo rows", async () => {
    const other = tx(9, { categoryId: 3 });
    seed({ transactions: [outgoing, incoming, other] });
    await useStore.getState().linkTransfer(7, 8);
    expect(useStore.getState().snapshot?.transactions.find((row) => row.id === 9)).toEqual(other);
});

it.each(["missing outgoing row", "active fill", "reviewed accounts"])(
    "reloads after linking remote transactions with %s",
    async (scenario) => {
        setPath("/transactions");
        seed({
            transactions: scenario === "missing outgoing row" ? [incoming] : [outgoing, incoming],
        });
        if (scenario === "active fill") useStore.setState({ txProgress: { loaded: 2, total: 3 } });
        vi.spyOn(api, "linkTransfer").mockResolvedValue({ transferId: "linked" });
        const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
        await useStore.getState().linkTransfer(
            7,
            8,
            scenario === "reviewed accounts"
                ? {
                      originalAccounts: [1, 2],
                      accountNames: ["Card", "Cash"],
                      toAccountId: 3,
                  }
                : undefined,
        );
        expect(load).toHaveBeenCalledOnce();
    },
);
