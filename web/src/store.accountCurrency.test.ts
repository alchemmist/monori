import { afterEach, expect, it } from "vitest";
import { useStore } from "./store.js";
import { resetStore, seed, setPath } from "./test/render.js";

afterEach(() => {
    setPath("/");
    resetStore();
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
