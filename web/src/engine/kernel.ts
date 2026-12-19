import init, { calculate, Session } from "../../mfk/mfk_wasm.js";
import type { Snapshot } from "../types.js";

await init();

type Index<T> = Record<string, T>;
export type Ratio = [string, string] | null;
export interface Annual {
    income: string;
    expense: string;
    net: string;
    savings: Ratio;
    average_expense: Ratio;
    months: number;
}
interface Matrix {
    top: string[];
    other: Index<string>;
    years: Index<string>;
    total: string;
}
interface Stats {
    median: string;
    count: number;
    largest: { fact: string; date: string; description: string; amount: string } | null;
    day: string[];
    weekday: string[];
    merchants: { name: string; fullName: string; total: string; count: number }[];
}
interface Analytics {
    monthly: Index<{ income: string; expense: string; cumulative_net: string }>;
    annual: Index<Annual>;
    totals: Annual;
    categories: Index<{ months: Index<string>; years: Index<string>; total: string }>;
    expense_matrix: Matrix;
    income_matrix: Matrix;
    income: Stats;
    expense: Stats;
}
interface Cell {
    assigned: string;
    outflow: string;
    balance: string;
    spent: string;
    goal?: { funded: string; target: string; percent: number; status: string };
}
interface Month {
    assigned: string;
    income: string;
    inflow: string;
    available: string;
    refunds: string;
    overspent: string;
    categories: Index<Cell>;
    groups: Index<{ assigned: string; outflow: string; positive: string }>;
}
interface Effects {
    budget: { months: Index<Month> };
    analytics: Analytics;
    ledger: { accounts: Index<{ accepted: string; observed: string }> };
    activity: {
        fact: string;
        category: string;
        account: string;
        date: string;
        signed: string;
        part: string | null;
        net: string;
        kind: string;
    }[];
}
interface Response<T> {
    value: T;
    effects: Effects;
    error?: { code: string; fact?: string };
    assignments: { period: string; category: string; amount: string }[];
}
export function number(text: string): number {
    const value = Number(text);
    if (!Number.isSafeInteger(value)) throw new RangeError(`Unrepresentable MFK value: ${text}`);
    return value;
}
export function period(year: number, month: number) {
    return `${year}-${String(month).padStart(2, "0")}`;
}
function encode(input: unknown) {
    return JSON.stringify(input, (_key, value: unknown) => {
        if (typeof value === "number" && !Number.isSafeInteger(value))
            throw new RangeError("MFK inputs require safe integers");
        return value;
    });
}
function read<T>(result: string): Response<T> {
    const response: Response<T> = JSON.parse(result);
    if (response.error)
        throw new Error(`MFK ${response.error.code}: ${response.error.fact ?? "request"}`);
    return response;
}
export function utility<T>(input: unknown): T {
    return read<T>(calculate(encode(input))).value;
}
export function ratio(pair: Ratio) {
    return pair ? number(pair[0]) / number(pair[1]) : null;
}
const books = new WeakMap<
    Snapshot,
    { floor: string; session: Session; results: Map<string, Effects> }
>();
export function open(snapshot: Snapshot, floor: string) {
    let cached = books.get(snapshot);
    if (!cached || cached.floor !== floor) {
        cached = { session: new Session(encode({ snapshot, floor })), floor, results: new Map() };
        books.set(snapshot, cached);
    }
    return cached;
}
export function context(from: string, through: string) {
    return { from, through, as_of: "9999-12-31", known_at: "9999-12-31" };
}
export function project(
    snapshot: Snapshot,
    options: {
        from?: string;
        through?: string;
        floor?: string;
        category?: number;
        account?: number;
        limit?: number;
        activity?: boolean;
    } = {},
) {
    const floor = options.floor ?? "0001-01";
    const dates = snapshot.transactions.map((t) => t.date.slice(0, 7));
    const from = options.from ?? dates.reduce((a, b) => (a < b ? a : b), dates[0] ?? floor);
    const through =
        options.through ?? options.from ?? dates.reduce((a, b) => (a > b ? a : b), from);
    const book = open(snapshot, floor);
    const key = encode({
        project: {
            ...context(from, through),
            category: options.category?.toString(),
            account: (
                options.account ?? (snapshot as Snapshot & { reportAccount?: number }).reportAccount
            )?.toString(),
            limit: options.limit,
            activity: options.activity,
        },
    });
    let result = book.results.get(key);
    if (!result) {
        result = read(book.session.execute(key)).effects;
        book.results.set(key, result);
    }
    return result;
}
export function transition(snapshot: Snapshot, from: string, through: string, commands: unknown[]) {
    return read(
        open(snapshot, from).session.execute(
            encode({ preview: { context: context(from, through), commands, compact: true } }),
        ),
    );
}

export function balances(snapshot: Snapshot, actual: Record<number, number> = {}) {
    return utility<Record<number, { accepted: string; delta: string | null }>>({
        balances: { snapshot, actual },
    });
}
