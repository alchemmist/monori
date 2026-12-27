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

/** The symbol printed after an amount; an unknown code prints as itself. */
export function currencySymbol(entries: Currency[], code: string | null | undefined) {
    const normalized = normalizeCurrency(code, "");
    return entries.find((entry) => entry.code === normalized)?.symbol ?? normalized;
}

export function currencyName(entries: Currency[], code: string | null | undefined) {
    const normalized = normalizeCurrency(code, "");
    return entries.find((entry) => entry.code === normalized)?.name ?? normalized;
}

/** Options for a select; an unknown code (older account, imported data) is kept
 * as its own option so editing an account never silently rewrites it. */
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
