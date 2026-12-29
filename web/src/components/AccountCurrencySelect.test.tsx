import { beforeEach, expect, it, vi } from "vitest";
import * as currencies from "../currencies.js";
import { useStore } from "../store.js";
import { renderUI, resetStore, screen, seed } from "../test/render.jsx";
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

it.each(["USD", "CHF", " legacy "])(
    "shows %s read-only without fetching options",
    async (currency) => {
        const load = vi.spyOn(currencies, "loadCurrencies").mockResolvedValue(catalog);
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const account = { id: 1, name: "Card", currency };
        const { user } = renderUI(<AccountEditTab account={account} onClose={vi.fn()} />);
        const field = screen.getByRole("textbox", { name: "Currency" });
        expect(field).toHaveAttribute("readonly");
        expect(screen.queryByRole("button", { name: /Currency/ })).not.toBeInTheDocument();
        await user.type(field, "EUR");
        expect(field).toHaveValue(currency);
        expect(load).not.toHaveBeenCalled();
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(patch).toHaveBeenCalledWith(1, expect.objectContaining({ name: "Card" }));
        expect(patch.mock.calls[0]?.[1]).not.toHaveProperty("currency");
    },
);

it("shows the latest stored label when switching accounts", () => {
    const account = { id: 1, name: "Card", currency: "USD" };
    const { rerender } = renderUI(<AccountEditTab account={account} onClose={vi.fn()} />);
    rerender(<AccountEditTab account={{ ...account, id: 2, currency: "CHF" }} onClose={vi.fn()} />);
    expect(screen.getByRole("textbox", { name: "Currency" })).toHaveValue("CHF");
});

it("keeps the default visible for a new account if the catalog fails", async () => {
    vi.spyOn(currencies, "loadCurrencies").mockRejectedValue(new Error("offline"));
    renderUI(<AccountEditTab account={{}} onClose={vi.fn()} />);
    expect(await screen.findByRole("status")).toHaveTextContent("Reopen this form to try again");
    expect(screen.getByRole("button", { name: /Currency/ })).toHaveTextContent("RUB");
});
