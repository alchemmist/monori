import { beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import type { Transaction, TransferReview } from "./types.js";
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

async function expectMissingDemoLeg(row: Transaction) {
    seed({ transactions: [row] });
    const before = useStore.getState().snapshot;
    await expect(useStore.getState().linkTransfer(7, 8)).rejects.toThrow(
        "Both transactions must be loaded",
    );
    expect(useStore.getState().snapshot).toBe(before);
}

it("rejects a demo link when the outgoing row is missing", () => expectMissingDemoLeg(incoming));
it("rejects a demo link when the incoming row is missing", () => expectMissingDemoLeg(outgoing));

it("reports missing demo rows before any snapshot is loaded", async () => {
    await expect(useStore.getState().linkTransfer(7, 8)).rejects.toThrow(
        "Both transactions must be loaded",
    );
});

it("distinguishes a same-account demo pair from missing rows", async () => {
    seed({ transactions: [outgoing, { ...incoming, accountId: 1 }] });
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

async function expectRemoteReload(review?: TransferReview) {
    setPath("/transactions");
    vi.spyOn(api, "linkTransfer").mockResolvedValue({ transferId: "linked" });
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    await useStore.getState().linkTransfer(7, 8, review);
    expect(load).toHaveBeenCalledOnce();
}

it("reloads after linking without the outgoing row", async () => {
    seed({ transactions: [incoming] });
    await expectRemoteReload();
});

it("reloads after linking without the incoming row", async () => {
    seed({ transactions: [outgoing] });
    await expectRemoteReload();
});

it("reloads after linking during an active fill", async () => {
    seed({ transactions: [outgoing, incoming] });
    useStore.setState({ txProgress: { loaded: 2, total: 3 } });
    await expectRemoteReload();
});

it("reloads after linking reviewed accounts", async () => {
    seed({ transactions: [outgoing, incoming] });
    await expectRemoteReload({
        originalAccounts: [1, 2],
        accountNames: ["Card", "Cash"],
        toAccountId: 3,
    });
});
