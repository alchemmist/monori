import { beforeEach, expect, it, vi } from "vitest";
import * as currencies from "../currencies.js";
import { useStore } from "../store.js";
import { renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { AccountEditTab } from "./AccountDialogs.jsx";

const catalog = [
    { code: "RUB", name: "Russian ruble", symbol: "₽", minorUnits: 2, accountPicker: true },
    { code: "USD", name: "US dollar", symbol: "$", minorUnits: 2, accountPicker: true },
    { code: "CHF", name: "Swiss franc", symbol: "CHF", minorUnits: 2, accountPicker: false },
];

beforeEach(() => {
    resetStore();
    seed({});
});

it("offers only eligible currencies when creating an account and saves the chosen code", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(catalog));
    const create = vi.spyOn(useStore.getState(), "createAccount").mockResolvedValue(1);
    const { user } = renderUI(<AccountEditTab account={{ name: "Cash" }} onClose={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: /Currency\s*RUB · Russian ruble/ }));
    expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
        "RUB · Russian ruble",
        "USD · US dollar",
    ]);
    await user.click(screen.getByRole("option", { name: "USD · US dollar" }));
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ currency: "USD" }));
});

it.each(["CHF", "XYZ"])(
    "keeps %s selectable on its own account after loading",
    async (currency) => {
        vi.spyOn(currencies, "loadCurrencies").mockResolvedValue(catalog);
        const account = { id: 1, name: "Card", currency };
        const { user } = renderUI(<AccountEditTab account={account} onClose={vi.fn()} />);
        const button = screen.getByRole("button", { name: /Currency/ });
        expect(button).toHaveTextContent(currency);
        expect(button).toBeDisabled();
        expect(screen.queryByText(/Could not load currencies/)).not.toBeInTheDocument();
        await waitFor(() => expect(button).toBeEnabled());
        expect(screen.queryByText(/Could not load currencies/)).not.toBeInTheDocument();
        await user.click(button);
        await user.click(screen.getByRole("option", { name: "USD · US dollar" }));
        await user.click(button);
        await user.click(screen.getByRole("option", { name: currency }));
        expect(button).toHaveTextContent(currency);
    },
);

it.each(["CHF", "XYZ", "USD"])("shows and saves %s if the catalog fails", async (currency) => {
    vi.spyOn(currencies, "loadCurrencies").mockRejectedValue(new Error("offline"));
    const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
    const account = { id: 1, name: "Card", currency };
    const { user } = renderUI(<AccountEditTab account={account} onClose={vi.fn()} />);
    expect(await screen.findByRole("status")).toHaveTextContent("Could not load currencies");
    const button = screen.getByRole("button", { name: /Currency/ });
    expect(button).toHaveTextContent(currency);
    expect(button).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(patch).toHaveBeenCalledWith(1, expect.objectContaining({ currency }));
});

it("uses the latest account code when the catalog arrives", async () => {
    vi.spyOn(currencies, "loadCurrencies").mockResolvedValue(catalog);
    const account = { id: 1, name: "Card", currency: "USD" };
    const { rerender } = renderUI(<AccountEditTab account={account} onClose={vi.fn()} />);
    rerender(<AccountEditTab account={{ ...account, currency: "CHF" }} onClose={vi.fn()} />);
    const button = screen.getByRole("button", { name: /Currency/ });
    await waitFor(() => expect(button).toBeEnabled());
    expect(button).toHaveTextContent("CHF");
});

it("keeps the default visible for a new account if the catalog fails", async () => {
    vi.spyOn(currencies, "loadCurrencies").mockRejectedValue(new Error("offline"));
    renderUI(<AccountEditTab account={{}} onClose={vi.fn()} />);
    expect(await screen.findByRole("status")).toHaveTextContent("Reopen this form to try again");
    expect(screen.getByRole("button", { name: /Currency/ })).toHaveTextContent("RUB");
});
