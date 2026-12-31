import { beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { buildSnapshot, resetStore, seed, setPath, tx } from "./test/render.js";

beforeEach(() => {
    resetStore();
    setPath("/transactions");
});

function deferred<T>() {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>((done) => {
        resolve = done;
    });
    return { promise, resolve };
}

const outgoing = tx(7, { accountId: 1, amount: -500 });
const incoming = tx(8, { accountId: 2, amount: 500 });
const linked = buildSnapshot({
    transactions: [
        { ...outgoing, transferId: "pair", categoryId: null },
        { ...incoming, transferId: "pair", categoryId: null },
        tx(9),
    ],
    transfers: [{ id: "pair", outTxId: 7, inTxId: 8, outCategoryId: 2, inCategoryId: 2 }],
    transactionsTotal: 3,
});

it("returns the committed link and reloads if the rows now have the same account", async () => {
    seed({ transactions: [outgoing, incoming] });
    const request = deferred<{ transferId: string }>();
    vi.spyOn(api, "linkTransfer").mockReturnValue(request.promise);
    const read = vi.spyOn(api, "snapshot").mockResolvedValue(linked);
    const linking = useStore.getState().linkTransfer(7, 8);
    seed({ transactions: [outgoing, { ...incoming, accountId: 1 }] });
    request.resolve({ transferId: "pair" });
    await expect(linking).resolves.toBe("pair");
    expect(read).toHaveBeenCalledOnce();
    expect(useStore.getState().snapshot).toEqual(linked);
});

it("keeps the successful link result when reloading stale accounts fails", async () => {
    seed({ transactions: [outgoing, { ...incoming, accountId: 1 }] });
    vi.spyOn(api, "linkTransfer").mockResolvedValue({ transferId: "pair" });
    vi.spyOn(api, "snapshot").mockRejectedValue(new Error("offline"));
    await expect(useStore.getState().linkTransfer(7, 8)).resolves.toBe("pair");
    expect(useStore.getState().error).toBe("Error: offline");
    expect(useStore.getState().snapshot?.transfers).toEqual([]);
});

it("does not append a second transfer after a concurrent read already linked the rows", async () => {
    seed({ transactions: [outgoing, incoming] });
    const request = deferred<{ transferId: string }>();
    vi.spyOn(api, "linkTransfer").mockReturnValue(request.promise);
    vi.spyOn(api, "snapshot").mockResolvedValue(linked);
    const linking = useStore.getState().linkTransfer(7, 8);
    await useStore.getState().load();
    request.resolve({ transferId: "pair" });
    await expect(linking).resolves.toBe("pair");
    expect(useStore.getState().snapshot?.transfers).toEqual(linked.transfers);
});

it("does not subtract deleted legs twice after a concurrent reload", async () => {
    useStore.setState({ snapshot: linked });
    const request = deferred<{ deleted: number }>();
    vi.spyOn(api, "deleteTransferWithLegs").mockReturnValue(request.promise);
    const remaining = buildSnapshot({ transactions: [tx(9)], transactionsTotal: 1 });
    const latest = buildSnapshot({
        transactions: [tx(9, { comment: "latest" })],
        transactionsTotal: 1,
    });
    const read = vi
        .spyOn(api, "snapshot")
        .mockResolvedValueOnce(remaining)
        .mockResolvedValue(latest);
    const deleting = useStore.getState().deleteTransferWithLegs("pair");
    await useStore.getState().load();
    request.resolve({ deleted: 2 });
    await deleting;
    expect(read).toHaveBeenCalledTimes(2);
    expect(useStore.getState().snapshot).toEqual(latest);
});

async function expectLateLinkReadDiscarded(preserveView: boolean) {
    const original = seed({ transactions: [outgoing, incoming] });
    const write = deferred<{ transferId: string }>();
    const read = deferred<typeof original>();
    const link = vi.spyOn(api, "linkTransfer").mockReturnValue(write.promise);
    const snapshot = vi.spyOn(api, "snapshot").mockReturnValue(read.promise);
    const linking = useStore.getState().linkTransfer(7, 8);
    const loading = useStore.getState().load({ preserveView });
    await vi.waitFor(() => expect(snapshot).toHaveBeenCalledOnce());
    write.resolve({ transferId: "pair" });
    await expect(linking).resolves.toBe("pair");
    read.resolve(original);
    await loading;
    expect(useStore.getState().snapshot?.transfers).toEqual(linked.transfers);
    expect(useStore.getState().snapshot?.transactions).toEqual(linked.transactions.slice(0, 2));
    expect(link).toHaveBeenCalledOnce();
}

it("discards an unlinked snapshot arriving after link success", () =>
    expectLateLinkReadDiscarded(false));
it("discards a preserving read arriving after link success", () =>
    expectLateLinkReadDiscarded(true));

async function expectLateDeleteReadDiscarded(preserveView: boolean) {
    useStore.setState({ snapshot: linked });
    const write = deferred<{ deleted: number }>();
    const read = deferred<typeof linked>();
    const remove = vi.spyOn(api, "deleteTransferWithLegs").mockReturnValue(write.promise);
    const snapshot = vi.spyOn(api, "snapshot").mockReturnValue(read.promise);
    const deleting = useStore.getState().deleteTransferWithLegs("pair");
    const loading = useStore.getState().load({ preserveView });
    await vi.waitFor(() => expect(snapshot).toHaveBeenCalledOnce());
    write.resolve({ deleted: 2 });
    await deleting;
    expect(useStore.getState().snapshot?.transactionsTotal).toBe(1);
    read.resolve(linked);
    await loading;
    expect(useStore.getState().snapshot).toMatchObject({
        transactions: [tx(9)],
        transfers: [],
        transactionsTotal: 1,
    });
    expect(remove).toHaveBeenCalledOnce();
}

it("discards a snapshot restoring deleted transfer legs and total", () =>
    expectLateDeleteReadDiscarded(false));
it("discards a preserving read restoring deleted transfer legs and total", () =>
    expectLateDeleteReadDiscarded(true));

it("subtracts both server deletions when neither leg has been paged in", async () => {
    useStore.setState({ snapshot: { ...linked, transactions: [tx(9)], transactionsTotal: 7 } });
    vi.spyOn(api, "deleteTransferWithLegs").mockResolvedValue({ deleted: 2 });
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    await useStore.getState().deleteTransferWithLegs("pair");
    expect(load).not.toHaveBeenCalled();
    expect(useStore.getState().snapshot).toMatchObject({
        transactions: [tx(9)],
        transfers: [],
        transactionsTotal: 5,
    });
});

async function expectReplacementSessionPreserved(change: "logout" | "token change") {
    useStore.setState({ snapshot: linked });
    const link = deferred<{ transferId: string }>();
    const remove = deferred<{ deleted: number }>();
    vi.spyOn(api, "linkTransfer").mockReturnValue(link.promise);
    vi.spyOn(api, "deleteTransferWithLegs").mockReturnValue(remove.promise);
    const read = deferred<typeof linked>();
    const snapshot = vi.spyOn(api, "snapshot").mockReturnValue(read.promise);
    const linking = useStore.getState().linkTransfer(1, 2);
    const deleting = useStore.getState().deleteTransferWithLegs("pair");
    if (change === "logout") useStore.getState().logout();
    else localStorage.setItem("monori_token", "replacement");
    seed({ transactions: [tx(9)] });
    const replacement = useStore.getState().snapshot;
    const loading = useStore.getState().load();
    await vi.waitFor(() => expect(snapshot).toHaveBeenCalledOnce());
    link.resolve({ transferId: "other" });
    remove.resolve({ deleted: 2 });
    await expect(linking).resolves.toBe("other");
    await deleting;
    expect(snapshot).toHaveBeenCalledOnce();
    expect(useStore.getState().snapshot).toBe(replacement);
    const latest = buildSnapshot({ transactions: [tx(10)] });
    read.resolve(latest);
    await expect(loading).resolves.toBeNull();
    expect(useStore.getState().snapshot).toEqual(latest);
}

it("ignores both transfer responses after logout", () =>
    expectReplacementSessionPreserved("logout"));
it("ignores both transfer responses after a token change", () =>
    expectReplacementSessionPreserved("token change"));
