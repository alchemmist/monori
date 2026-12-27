import { expect, it, vi } from "vitest";
import {
    currencyName,
    currencyOptions,
    currencySymbol,
    DEFAULT_CURRENCY,
    normalizeCurrency,
} from "./currencies.js";

const catalog = [
    { code: "RUB", name: "Russian ruble", symbol: "₽", minorUnits: 2, accountPicker: true },
    { code: "GEL", name: "Georgian lari", symbol: "₾", minorUnits: 2, accountPicker: false },
    { code: "CHF", name: "Swiss franc", symbol: "CHF", minorUnits: 2, accountPicker: true },
];

it("shares the request between editors and caches the result", async () => {
    vi.resetModules();
    const { loadCurrencies } = await import("./currencies.js");
    const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(catalog));
    const loads = await Promise.all([loadCurrencies(), loadCurrencies()]);
    expect(loads).toEqual([catalog, catalog]);
    expect(await loadCurrencies()).toEqual(catalog);
    expect(fetch).toHaveBeenCalledExactlyOnceWith("/api/currencies");
});

it("retries after HTTP or invalid catalog responses", async () => {
    vi.resetModules();
    const { loadCurrencies } = await import("./currencies.js");
    vi.spyOn(globalThis, "fetch")
        .mockResolvedValueOnce(Response.json(catalog, { status: 503 }))
        .mockResolvedValueOnce(Response.json([{ code: "RUB" }]))
        .mockResolvedValueOnce(Response.json([]))
        .mockResolvedValueOnce(Response.json(catalog));
    await expect(loadCurrencies()).rejects.toThrow();
    await expect(loadCurrencies()).rejects.toThrow();
    await expect(loadCurrencies()).rejects.toThrow();
    expect(await loadCurrencies()).toEqual(catalog);
});

it("uses server eligibility and order, not a local list of exceptions", () => {
    const options = [
        { value: "RUB", label: "RUB · Russian ruble" },
        { value: "CHF", label: "CHF · Swiss franc" },
    ];
    expect(currencyOptions(catalog)).toEqual(options);
    for (const current of ["", "   ", null, undefined, "RUB", " chf "]) {
        expect(currencyOptions(catalog, current)).toEqual(options);
    }
    for (const code of ["XYZ", "GEL"]) {
        expect(currencyOptions(catalog, ` ${code.toLowerCase()} `)).toEqual([
            { value: code, label: code },
            ...options,
        ]);
    }
});

it("normalizes codes without rejecting legacy data", () => {
    expect(DEFAULT_CURRENCY).toBe("RUB");
    expect(normalizeCurrency(" gel ")).toBe("GEL");
    expect(normalizeCurrency("xyz")).toBe("XYZ");
    expect(normalizeCurrency(null)).toBe("RUB");
    expect(normalizeCurrency("")).toBe("RUB");
    expect(normalizeCurrency(undefined, "USD")).toBe("USD");
    expect(normalizeCurrency("   ", "")).toBe("");
});

it("looks up names and symbols and falls back to the normalized code", () => {
    expect(currencySymbol(catalog, "RUB")).toBe("₽");
    expect(currencySymbol(catalog, "gel")).toBe("₾");
    expect(currencyName(catalog, " GEL ")).toBe("Georgian lari");
    expect(currencyName(catalog, " xyz ")).toBe("XYZ");
    expect(currencySymbol(catalog, "xyz")).toBe("XYZ");
    expect(currencySymbol(catalog, "")).toBe("");
    expect(currencyName(catalog, null)).toBe("");
});
