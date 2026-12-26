import { DEFAULT_CURRENCY, normalizeCurrency } from "./currencies.js";
import type { Account, ExchangeRate, Id } from "./types.js";

export function ratesByCode(rates: ExchangeRate[] = []): Map<string, number> {
    const map = new Map(rates.map((rate) => [normalizeCurrency(rate.code), rate.rate]));
    map.set(DEFAULT_CURRENCY, 1);
    return map;
}

/** Round an exact ratio to the nearest even minor unit. */
export function roundRatio(numerator: bigint, denominator: bigint): number {
    // Stryker disable next-line EqualityOperator: at zero either reading of the sign rounds to the positive zero the ledger canonically uses
    const negative = numerator < 0n !== denominator < 0n;
    // Stryker disable next-line EqualityOperator: -0n === 0n, so the boundary is unobservable
    const dividend = numerator < 0n ? -numerator : numerator;
    // Stryker disable next-line EqualityOperator: -0n === 0n, so the boundary is unobservable (a zero divisor never survives the division)
    const divisor = denominator < 0n ? -denominator : denominator;
    let rounded = dividend / divisor;
    const twiceRemainder = (dividend % divisor) * 2n;
    if (twiceRemainder > divisor || (twiceRemainder === divisor && rounded % 2n === 1n)) {
        rounded += 1n;
    }
    if (rounded > BigInt(Number.MAX_SAFE_INTEGER)) {
        throw new Error("Converted amount exceeds the supported money range");
    }
    return negative && rounded !== 0n ? -Number(rounded) : Number(rounded);
}

function decimalRatio(value: number): [bigint, bigint] {
    const text = value.toString();
    const exponentAt = text.indexOf("e");
    const exponent = exponentAt === -1 ? 0 : Number(text.slice(exponentAt + 1));
    const coefficient = exponentAt === -1 ? text : text.slice(0, exponentAt);
    const dot = coefficient.indexOf(".");
    const fractionDigits = dot === -1 ? 0 : coefficient.length - dot - 1;
    const digits = BigInt(coefficient.replace(".", ""));
    const power = exponent - fractionDigits;
    // Stryker disable next-line EqualityOperator: power===0 puts a 1n denominator in both branches, so the boundary is unobservable
    return power >= 0 ? [digits * 10n ** BigInt(power), 1n] : [digits, 10n ** BigInt(-power)];
}

function rateFor(table: Map<string, number>, code: string): number {
    const rate = table.get(code) ?? NaN;
    if (!Number.isFinite(rate) || rate <= 0) {
        throw new Error(`Missing exchange rate for ${code}`);
    }
    return rate;
}

export function convertAmount(
    amount: number,
    from: string | undefined,
    to: string,
    rates: ExchangeRate[] | Map<string, number>,
): number {
    const source = normalizeCurrency(from);
    const target = normalizeCurrency(to);
    if (source === target) return amount;
    const table = rates instanceof Map ? rates : ratesByCode(rates);
    const [sourceNumerator, sourceDenominator] = decimalRatio(rateFor(table, source));
    const [targetNumerator, targetDenominator] = decimalRatio(rateFor(table, target));
    const numerator = BigInt(amount) * sourceNumerator * targetDenominator;
    const denominator = sourceDenominator * targetNumerator;
    return roundRatio(numerator, denominator);
}

export function totalInBase(
    accounts: Array<Pick<Account, "id" | "currency" | "archived">>,
    balances: Map<Id, number>,
    base: string,
    rates: ExchangeRate[],
): number {
    const table = ratesByCode(rates);
    return accounts.reduce(
        (total, account) =>
            account.archived
                ? total
                : total +
                  convertAmount(balances.get(account.id) ?? 0, account.currency, base, table),
        0,
    );
}

export function isMixedCurrency(
    accounts: Array<Pick<Account, "currency" | "archived">>,
    base: string,
): boolean {
    const target = normalizeCurrency(base);
    return accounts.some(
        (account) => !account.archived && normalizeCurrency(account.currency) !== target,
    );
}
