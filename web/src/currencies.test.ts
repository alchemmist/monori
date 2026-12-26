import { describe, expect, it } from "vitest";
import {
    CURRENCIES,
    currencyName,
    currencyOptions,
    currencySymbol,
    DEFAULT_CURRENCY,
    normalizeCurrency,
} from "./currencies.js";

it("defines the ordered two-decimal registry", () => {
    expect(DEFAULT_CURRENCY).toBe("RUB");
    expect(CURRENCIES.map(({ code, name, symbol }) => [code, name, symbol])).toEqual([
        ["RUB", "Russian ruble", "₽"],
        ["USD", "US dollar", "$"],
        ["EUR", "Euro", "€"],
        ["GBP", "Pound sterling", "£"],
        ["CHF", "Swiss franc", "CHF"],
        ["KZT", "Kazakhstani tenge", "₸"],
        ["BYN", "Belarusian ruble", "Br"],
        ["GEL", "Georgian lari", "₾"],
        ["AMD", "Armenian dram", "֏"],
        ["TRY", "Turkish lira", "₺"],
        ["AED", "UAE dirham", "AED"],
        ["CNY", "Chinese yuan", "¥"],
        ["RSD", "Serbian dinar", "RSD"],
    ]);
});

describe("currencyOptions", () => {
    it("keeps the existing account choices in order without adding CHF", () => {
        const options = currencyOptions();
        expect(options.map((o) => o.value).join(" ")).toBe(
            "RUB USD EUR GBP KZT BYN GEL AMD TRY AED CNY RSD",
        );
        expect(options[0]).toEqual({ value: "RUB", label: "RUB · Russian ruble" });
        for (const current of ["", "   ", null, undefined, "RUB", "usd", " eur ", "Gbp"]) {
            expect(currencyOptions(current)).toEqual(options);
        }
    });

    it("retains off-list selections as bare codes without changing other choices", () => {
        for (const code of ["XYZ", "CHF"]) {
            expect(currencyOptions(` ${code.toLowerCase()} `)).toEqual([
                { value: code, label: code },
                ...currencyOptions(),
            ]);
        }
    });
});

it("normalizes codes without rejecting legacy data", () => {
    expect(normalizeCurrency(" gel ")).toBe("GEL");
    expect(normalizeCurrency("xyz")).toBe("XYZ");
    expect(normalizeCurrency(null)).toBe("RUB");
    expect(normalizeCurrency("")).toBe("RUB");
    expect(normalizeCurrency(undefined, "USD")).toBe("USD");
    expect(normalizeCurrency("   ", "")).toBe("");
});

it("looks up names and symbols and falls back to the normalized code", () => {
    expect(currencySymbol("RUB")).toBe("₽");
    expect(currencySymbol("gel")).toBe("₾");
    expect(currencyName(" GEL ")).toBe("Georgian lari");
    expect(currencyName(" xyz ")).toBe("XYZ");
    expect(currencySymbol("xyz")).toBe("XYZ");
    expect(currencySymbol("")).toBe("");
    expect(currencyName(null)).toBe("");
});
