/**
 * Synthetic sample dataset for the public /demo page. Deterministic (seeded),
 * no real figures — generated so every screen looks populated: income vs
 * expenses over two years, a full-year budget grid, and a long transaction
 * list. Amounts are integer kopecks, dates are YYYY-MM-DD, matching the shape
 * the API's /snapshot returns.
 */

import { compareTx } from "../mergeTransactions.js";
import type { BudgetCell, Snapshot, Transaction, Transfer } from "../types.js";
import { CURRENCIES } from "../currencies.js";

const R = (rub: number) => Math.round(rub * 100); // rubles -> kopecks
const DEMO_RUB_RATES: Record<string, number> = {
    RUB: 1,
    USD: 90,
    EUR: 98,
    GBP: 116,
    CHF: 102,
    KZT: 0.18,
    BYN: 28,
    GEL: 33,
    AMD: 0.23,
    TRY: 2.5,
    AED: 24.5,
    CNY: 12.5,
    RSD: 0.84,
};

function rng(seed: number) {
    return function () {
        seed |= 0;
        seed = (seed + 0x6d2b79f5) | 0;
        let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}
const rand = rng(20260711);
const pick = <T>(items: T[]): T => items[Math.floor(rand() * items.length)]!;
const between = (a: number, b: number) => a + rand() * (b - a);

const ACCOUNTS = [
    {
        id: 1,
        name: "T-Bank",
        type: "card",
        icon: "card",
        color: "#eab308",
        iconImage: null,
        currency: "RUB",
        sort: 1,
        archived: false,
        openingBalance: R(45000),
        openingDate: "2025-01-01",
    },
    {
        id: 2,
        name: "Cash",
        type: "cash",
        icon: "ruble",
        color: "#10b981",
        iconImage: null,
        currency: "RUB",
        sort: 2,
        archived: false,
        openingBalance: R(8000),
        openingDate: "2025-01-01",
    },
];

const GROUPS = [
    { id: 1, name: "Income", kind: "income" },
    { id: 2, name: "Fixed expenses", kind: "expense" },
    { id: 3, name: "Daily living", kind: "expense" },
    { id: 4, name: "Lifestyle", kind: "expense" },
    { id: 5, name: "Savings", kind: "expense" },
    { id: 6, name: "Home & pets", kind: "expense" },
    { id: 7, name: "Learning & hobbies", kind: "expense" },
];

// [groupId, name, keywords, monthlyBudgetRub, txPerMonth, [minRub, maxRub], merchants[]]
type CategorySeed = [number, string, string, number, number, [number, number], string[]];

const CATS: CategorySeed[] = [
    [1, "Salary", "payroll|salary", 0, 0, [0, 0], ["Acme Corp payroll"]],
    [1, "Freelance", "invoice|freelance", 0, 0, [0, 0], ["Client invoice"]],

    [2, "Rent", "rent|landlord", 65000, 1, [65000, 65000], ["Landlord"]],
    [2, "Utilities", "utility|electric|water", 8000, 1, [6500, 9500], ["Utility Co"]],
    [
        2,
        "Internet & mobile",
        "internet|mobile|carrier",
        1800,
        2,
        [700, 1200],
        ["Mobile Carrier", "Fiber ISP"],
    ],
    [
        2,
        "Subscriptions",
        "streaming|subscription",
        2400,
        3,
        [199, 1290],
        ["Streaming+", "Music One", "Cloud Drive", "News Daily"],
    ],

    [
        3,
        "Groceries",
        "market|grocery|supermarket",
        36000,
        13,
        [350, 4200],
        ["Green Grocer", "Daily Market", "Fresh Mart", "Corner Store"],
    ],
    [
        3,
        "Cafes & restaurants",
        "cafe|restaurant|coffee",
        13000,
        9,
        [250, 2600],
        ["Corner Cafe", "Sushi Place", "Burger Yard", "Bean Bar"],
    ],
    [
        3,
        "Transport",
        "transit|taxi|ride|fuel",
        5500,
        12,
        [80, 900],
        ["City Transit", "QuickRide", "Fuel Stop"],
    ],
    [
        3,
        "Health & pharmacy",
        "pharmacy|clinic|health",
        3500,
        2,
        [400, 3200],
        ["Pharmacy Plus", "City Clinic"],
    ],

    [
        4,
        "Clothes",
        "clothes|apparel|fashion",
        7000,
        2,
        [1200, 6800],
        ["Fashion Store", "Shoe Room", "Outfitters"],
    ],
    [
        4,
        "Entertainment",
        "cinema|game|event",
        5500,
        4,
        [400, 2800],
        ["Cinema", "Game Store", "Concert Hall"],
    ],
    [4, "Gifts", "gift|present", 3000, 1, [1000, 5000], ["Gift Shop"]],

    [5, "Emergency fund", "repair", 15000, 1, [900, 4600], ["Repair Service"]],
    [5, "Vacation", "hotel|airline", 12000, 1, [3500, 14500], ["City Hotel", "Airline Tickets"]],

    [1, "Interest", "interest", 0, 1, [900, 2300], ["Savings interest"]],
    [1, "Cashback", "cashback", 0, 1, [600, 1700], ["Card cashback"]],
    [2, "Insurance", "insurance", 2200, 1, [1800, 2200], ["Home Insurance"]],
    [2, "Parking", "parking", 3000, 1, [2500, 3200], ["City Parking"]],
    [3, "Personal care", "barber|salon", 2500, 2, [550, 1700], ["Barber Shop", "Salon"]],
    [3, "Laundry", "laundry", 1100, 1, [500, 1400], ["Fresh Laundry"]],
    [4, "Fitness", "fitness", 3200, 1, [2600, 3400], ["Fitness Club"]],
    [6, "Cleaning supplies", "cleaning", 1500, 2, [300, 900], ["Cleaning Depot"]],
    [6, "Pet food", "pet food", 3400, 2, [950, 2100], ["Pet Food Store"]],
    [6, "Plants", "garden", 1200, 1, [400, 1500], ["Garden Center"]],
    [6, "Home decor", "decor", 2100, 1, [800, 2900], ["Decor Studio"]],
    [7, "Books", "bookstore", 1800, 2, [350, 1100], ["Bookstore"]],
    [7, "Language classes", "language", 4800, 4, [900, 1300], ["Language School"]],
    [7, "Art supplies", "art supplies", 1600, 1, [700, 2100], ["Art Supplies"]],
    [7, "Photography", "photo", 2300, 1, [800, 2900], ["Photo Lab"]],
];

function build(): Snapshot {
    const categories = CATS.map(([groupId, name, keywords], i) => ({
        id: i + 1,
        groupId,
        name,
        keywords,
        sort: i,
        archived: false,
    }));
    const catId = new Map(categories.map((c) => [c.name, c.id]));
    const categoryId = (name: string): number => {
        const id = catId.get(name);
        if (id === undefined) throw new Error(`unknown demo category: ${name}`);
        return id;
    };

    // month range: 2025-01 .. 2026-12
    const months: Array<[number, number]> = [];
    for (let y = 2025; y <= 2026; y++) {
        for (let m = 1; m <= 12; m++) {
            months.push([y, m]);
        }
    }

    const budgets: BudgetCell[] = [];
    const transactions: Transaction[] = [];
    const transfers: Transfer[] = [];
    let tid = 1;
    let cashBalance = R(8000);
    const day2 = (n: number) => String(n).padStart(2, "0");

    for (const [y, m] of months) {
        // budgets for every expense category
        for (const [groupId, name, , budgetRub] of CATS) {
            if (groupId === 1 || !budgetRub) continue;
            budgets.push({ categoryId: categoryId(name), year: y, month: m, amount: R(budgetRub) });
        }

        // income: salary every month, freelance ~40% of months
        transactions.push({
            id: tid++,
            date: `${y}-${day2(m)}-05`,
            amount: R(Math.round(between(209000, 218000))),
            description: "Acme Corp payroll",
            bankCategory: "Salary",
            categoryId: categoryId("Salary"),
            accountId: 1,
            transferId: null,
            comment: "",
        });
        if (rand() < 0.4) {
            transactions.push({
                id: tid++,
                date: `${y}-${day2(m)}-${day2(10 + Math.floor(rand() * 12))}`,
                amount: R(Math.round(between(8000, 24000))),
                description: "Client invoice",
                bankCategory: "Transfer",
                categoryId: categoryId("Freelance"),
                accountId: 1,
                transferId: null,
                comment: "",
            });
        }

        // monthly cash withdrawal, represented as a transfer T-Bank -> Cash
        const withdrawal = R(Math.round(between(6000, 12000)));
        const transferId = `demo-tr-${y}-${m}`;
        transfers.push({
            id: transferId,
            outTxId: tid,
            inTxId: tid + 1,
            origin: "matched",
            note: "Cash withdrawal",
            createdAt: `${y}-${day2(m)}-03`,
        });
        transactions.push({
            id: tid++,
            date: `${y}-${day2(m)}-03`,
            amount: -withdrawal,
            description: "Transfer",
            bankCategory: "",
            mcc: "",
            categoryId: null,
            accountId: 1,
            transferId,
            comment: "Cash withdrawal",
            source: "transfer",
        });
        cashBalance += withdrawal;
        transactions.push({
            id: tid++,
            date: `${y}-${day2(m)}-03`,
            amount: withdrawal,
            description: "Transfer",
            bankCategory: "",
            mcc: "",
            categoryId: null,
            accountId: 2,
            transferId,
            comment: "Cash withdrawal",
            source: "transfer",
        });

        // Recurring income and expenses; groceries, cafes and transport partly paid in cash
        const cashCats = new Set(["Groceries", "Cafes & restaurants", "Transport"]);
        for (const [groupId, name, , , perMonth, [lo, hi], merchants] of CATS) {
            if (!perMonth) continue;
            const n = Math.max(1, Math.round(perMonth * between(0.7, 1.15)));
            for (let k = 0; k < n; k++) {
                const amount = R(between(lo, hi));
                const cashCandidate = cashCats.has(name) && rand() < 0.35;
                const accountId = cashCandidate && cashBalance >= amount ? 2 : 1;
                if (accountId === 2) cashBalance -= amount;
                transactions.push({
                    id: tid++,
                    date: `${y}-${day2(m)}-${day2(1 + Math.floor(rand() * 27))}`,
                    amount: groupId === 1 ? amount : -amount,
                    description: pick(merchants),
                    bankCategory: name,
                    categoryId: categoryId(name),
                    accountId,
                    transferId: null,
                    comment: "",
                });
            }
        }
    }

    transactions.sort(compareTx);

    return {
        accounts: ACCOUNTS.map((account) => ({
            ...account,
            openingBaseAmount: account.openingBalance,
        })),
        groups: GROUPS,
        categories,
        budgets,
        transactions: transactions.map((transaction) => ({
            ...transaction,
            currency: "RUB",
            baseAmount: transaction.amount,
            accountAmount: transaction.amount,
        })),
        transfers,
        baseCurrency: "RUB",
        rates: CURRENCIES.map(({ code }) => ({ code, rate: DEMO_RUB_RATES[code]! })),
    };
}

export const demoSnapshot = build();

// The signed-in seeder uses dates to deduplicate transfers. Only change the
// isolated preview copy, never the canonical data used for persistent imports.
export function createDemoView(mode: string): Snapshot {
    const view = structuredClone(demoSnapshot);
    if (mode === "development") {
        const dates = new Map<number, string>();
        view.transfers.slice(-3).forEach((transfer, i) => {
            const date = `2026-12-${28 + i}`;
            transfer.createdAt = date;
            dates.set(transfer.outTxId, date);
            dates.set(transfer.inTxId, date);
        });
        for (const row of view.transactions) row.date = dates.get(row.id) ?? row.date;
        view.transactions.sort(compareTx);
    }
    return view;
}
