import { z } from "zod";

const currencySchema = z.strictObject({
    code: z.string(),
    name: z.string(),
    symbol: z.string(),
    minorUnits: z.number(),
    accountPicker: z.boolean(),
});

export type Currency = z.infer<typeof currencySchema>;
export const DEFAULT_CURRENCY = "RUB";

let catalog: Promise<Currency[]> | undefined;

async function fetchCurrencies() {
    const response = await fetch("/api/currencies");
    if (!response.ok) throw new Error("Currency catalog unavailable");
    return z
        .array(currencySchema)
        .nonempty()
        .parse(await response.json());
}

export function loadCurrencies() {
    catalog ??= fetchCurrencies().catch((error: unknown) => {
        catalog = undefined;
        throw error;
    });
    return catalog;
}

/** " gel " -> "GEL"; anything blank becomes the fallback */
export function normalizeCurrency(code: string | null | undefined, fallback = DEFAULT_CURRENCY) {
    const normalized = String(code ?? "")
        .trim()
        .toUpperCase();
    return normalized || fallback;
}

/** Keep an unknown initial code as its own option in a prefilled select. */
export function currencyOptions(entries: Currency[], current?: string | null) {
    const options = entries
        .filter((c) => c.accountPicker)
        .map((c) => ({
            value: c.code,
            label: `${c.code} · ${c.name}`,
        }));
    const code = normalizeCurrency(current, "");
    if (code && !options.some((option) => option.value === code)) {
        options.unshift({ value: code, label: code });
    }
    return options;
}
