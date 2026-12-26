import { DEFAULT_CURRENCY } from "../currencies.js";
import { convertAmount } from "../money.js";
import type { Account, Snapshot, Transaction } from "../types.js";

/** The amount a transaction contributes to reporting-currency totals. */
export function reported(transaction: Pick<Transaction, "amount" | "baseAmount">): number {
    return transaction.baseAmount ?? transaction.amount;
}

export type OpeningAccount = Pick<Account, "id" | "openingBalance"> &
    Partial<Pick<Account, "openingDate" | "offBudget" | "openingBaseAmount" | "currency">>;

export function reportingAccounts(
    accounts: OpeningAccount[],
    baseCurrency = DEFAULT_CURRENCY,
    rates: Snapshot["rates"] = [],
) {
    return accounts.map((a) => {
        const amount = a.openingBalance ?? 0;
        if (
            a.openingBaseAmount != null ||
            amount === 0 ||
            a.currency == null ||
            a.currency === baseCurrency
        )
            return a;
        return { ...a, openingBaseAmount: convertAmount(amount, a.currency, baseCurrency, rates) };
    });
}
