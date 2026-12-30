import { afterEach, expect, it } from "vitest";
import { useStore } from "./store.js";
import { resetStore, seed, setPath } from "./test/render.js";

afterEach(() => {
    setPath("/");
    resetStore();
});

it("rejects a currency patch for a missing demo account without changing the snapshot", async () => {
    setPath("/demo");
    seed();
    const { snapshot, patchAccount } = useStore.getState();
    await expect(patchAccount(-1, { currency: "USD" })).rejects.toThrow(
        "Account currency cannot be changed",
    );
    expect(useStore.getState().snapshot).toBe(snapshot);
});

it("fixes the demo account currency at creation even for direct store calls", async () => {
    setPath("/demo");
    seed();
    const { createAccount, patchAccount } = useStore.getState();
    const id = await createAccount({ name: "Vault", currency: "USD" });
    const account = () => useStore.getState().snapshot?.accounts.find((a) => a.id === id);
    expect(account()).toMatchObject({ name: "Vault", currency: "USD" });
    await expect(patchAccount(id, { currency: "EUR", name: "Changed" })).rejects.toThrow(
        /currency/i,
    );
    expect(account()).toMatchObject({ name: "Vault", currency: "USD" });
    await patchAccount(id, { currency: "USD", name: "Wallet" });
    expect(account()).toMatchObject({ name: "Wallet", currency: "USD" });
    await patchAccount(id, { archived: true });
    expect(account()).toMatchObject({ archived: true, currency: "USD" });
});
