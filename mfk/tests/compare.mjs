import { deepStrictEqual as equal } from "node:assert";
import { readFileSync } from "node:fs";
import { performance } from "node:perf_hooks";
import { computeRange } from "../../target/mfk-baseline/engine/budget.js";
import {
    accountBalances,
    monthlySeries,
    weekdayProfile,
    dayOfMonthProfile,
    txStats,
    incomeStats,
    categoryTotals,
    topMerchants,
} from "../../target/mfk-baseline/engine/analytics.js";
import { goalProgress } from "../../target/mfk-baseline/engine/goals.js";
import init, { Session, calculate } from "../../target/mfk-web/mfk_wasm.js";
const bytes = readFileSync("target/mfk-web/mfk_wasm_bg.wasm");
const t = performance.now();
const wasm = await init({ module_or_path: bytes });
console.log({ bytes: bytes.length, startup: performance.now() - t });
const context = { as_of: "2026-12-31", known_at: "2026-12-31", from: "2026-01" };
const action = { project: context };
const preview = {
    preview: {
        context,
        compact: true,
        commands: [{ assign: { category: "food", period: "2026-01", amount: "31415" } }],
    },
};
function timed(f) {
    const start = performance.now();
    const value = f();
    return [value, Math.round((performance.now() - start) * 10) / 10];
}
function snapshot(n) {
    const state = {
        currency: "RUB",
        accounts: ["a", "b"],
        categories: [
            { id: "food", group: "expense" },
            { id: "salary", group: "income" },
            { id: "trip", group: "goal", goal: "100000" },
        ],
        groups: { expense: "expense", income: "income", goal: "goal" },
        facts: [],
        assignments: [],
    };
    const old = {
        accounts: [{ id: "a", openingBalance: 10000, openingDate: "2026-01-01" }, { id: "b" }],
        groups: Object.entries(state.groups).map(([id, kind]) => ({ id, kind })),
        categories: state.categories.map(({ id, group, goal }) => ({
            id,
            groupId: group,
            name: id,
            goalTarget: Number(goal ?? 0),
        })),
        transactions: [],
        budgets: [],
    };
    state.facts.push({
        movement: {
            id: "opening",
            account: "a",
            amount: "10000",
            currency: "RUB",
            date: "2026-01-01",
        },
        operation: "opening_balance",
    });
    for (let month = 1; month <= 12; month++)
        for (const category of ["food", "trip"]) {
            const amount = month * 100;
            state.assignments.push({
                category,
                amount: String(amount),
                period: `2026-${String(month).padStart(2, "0")}`,
            });
            old.budgets.push({ categoryId: category, year: 2026, month, amount });
        }
    for (let j = 0; j < n; j++) {
        const i = j % 10,
            id = String(j),
            account = i === 1 || i === 4 ? "b" : "a",
            month = (Math.floor(j / 10) % 11) + 1;
        const date = `2026-${String(month + Number(i === 1)).padStart(2, "0")}-${String(1 + (j % 27)).padStart(2, "0")}`;
        const amount = [-500, 50, 1000, -100, 100, -77, -300, -112, -221, -70][i];
        const categoryId = i === 2 ? "salary" : i >= 3 && i <= 6 ? null : "food";
        const description = `Shop ${String.fromCharCode(65 + i)} ${j % 37}`;
        const operation =
            [
                { expense: { category: "food" } },
                { refund: { purchase: String(j - 1) } },
                { income: { category: "salary" } },
                { transfer: { credit: String(j + 1) } },
                null,
                null,
                {
                    expense: {
                        parts: [
                            { id: "left", category: "food", amount: "200" },
                            { id: "right", category: "trip", amount: "100" },
                        ],
                    },
                },
            ][i] ?? (i >= 7 ? { expense: { category: "food" } } : null);
        state.facts.push({
            movement: { id, account, amount: String(amount), currency: "RUB", date },
            operation,
            description,
        });
        old.transactions.push({
            date,
            id,
            amount,
            categoryId,
            accountId: account,
            description,
            refundOfId: i === 1 ? String(j - 1) : null,
            transferId: i === 3 || i === 4 ? String(j - (i === 4 ? 1 : 0)) : null,
            splits:
                i === 6
                    ? [
                          { id: "left", categoryId: "food", amount: -200 },
                          { id: "right", categoryId: "trip", amount: -100 },
                      ]
                    : [],
        });
    }
    return { state, old };
}
for (const n of [1000, 10000, 100000]) {
    const { state, old } = snapshot(n);
    const [baseline, legacy] = timed(() => ({
        year: computeRange(old, 2026, 2026).get(2026),
        ledger: accountBalances(old),
        monthly: monthlySeries(old),
        weekday: weekdayProfile(old, "2026"),
        day: dayOfMonthProfile(old, "2026"),
        expense: txStats(old, "2026"),
        income: incomeStats(old, "2026"),
        totals: categoryTotals(old),
        merchants: topMerchants(old, "2026"),
    }));
    const [input, serialize] = timed(() => JSON.stringify(state));
    const [session, load] = timed(() => new Session(input));
    try {
        const [result, project] = timed(() => JSON.parse(session.execute(JSON.stringify(action))));
        const [next, edit] = timed(() => JSON.parse(session.execute(JSON.stringify(preview))));
        const [full, rebuild] = timed(() =>
            JSON.parse(
                calculate(
                    JSON.stringify({
                        version: 1,
                        state: { ...state, assignments: next.assignments },
                        action,
                    }),
                ),
            ),
        );
        equal(next.effects, full.effects);
        const wasmMiB = wasm.memory.buffer.byteLength / 1048576;
        const applied = JSON.parse(
            session.execute(
                JSON.stringify({ apply: { context, commands: preview.preview.commands } }),
            ),
        );
        equal(next.assignments, applied.state.assignments);
        const { ledger, budget, analytics } = result.effects;
        for (const [id, balance] of baseline.ledger)
            equal(ledger.accounts[id].accepted, String(balance));
        for (const [period, { expense, income }] of baseline.monthly) {
            equal(analytics.monthly[period].expense, String(expense));
            equal(analytics.monthly[period].income, String(income));
        }
        equal(analytics.expense.weekday, baseline.weekday.map(String));
        equal(analytics.expense.day, baseline.day.map(String));
        for (const kind of ["expense", "income"])
            for (const field of ["median", "count"])
                equal(Number(analytics[kind][field]), baseline[kind][field]);
        for (const row of baseline.totals) {
            equal(
                Object.hasOwn(analytics.categories, row.id),
                true,
                `Missing analytics category ${row.id}`,
            );
            equal(analytics.categories[row.id].total, String(row.total));
        }
        equal(
            analytics.expense.merchants,
            baseline.merchants.map(({ name, total, count }) => ({
                name,
                total: String(total),
                count,
            })),
        );
        const trip = old.categories.find((category) => category.id === "trip");
        for (let i = 0; i < 12; i++) {
            const month = budget.months[`2026-${String(i + 1).padStart(2, "0")}`];
            for (const key of ["available", "overspent", "refunds"])
                equal(month[key], String(baseline.year[key][i]));
            for (const [key, cells] of baseline.year.byCategory) {
                equal(month.categories[key].balance, String(cells[i].balance));
                equal(month.categories[key].outflow, String(cells[i].outflows));
            }
            equal(
                month.categories.trip.goal.percent,
                goalProgress(trip, old.budgets, 2026, i + 1).percent,
            );
        }
        console.log({
            n,
            legacy,
            serialize,
            load,
            project,
            edit,
            rebuild,
            wasmMiB,
        });
    } finally {
        session.free();
    }
}
