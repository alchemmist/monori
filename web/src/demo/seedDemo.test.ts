import { beforeEach, describe, expect, it, vi } from "vitest";
import { replayLinks } from "./replayLinks.js";
import { seedDemoData } from "./seedDemo.js";
import { createDemoView, datasetRef, demoSnapshot } from "./demoData.js";
import { api } from "../api.js";
import { buildSnapshot, tx as makeTx } from "../test/render.js";
import type { Transaction } from "../types.js";

vi.mock("../api.js", () => ({
    api: {
        snapshot: vi.fn(),
        patchAccount: vi.fn(),
        createAccount: vi.fn(),
        createGroup: vi.fn(),
        archiveGoal: vi.fn(),
        patchCategory: vi.fn(),
        createCategory: vi.fn(),
        bulkBudgets: vi.fn(),
        importCommit: vi.fn(),
        transactions: vi.fn(),
        hiddenTx: vi.fn(),
        patchTx: vi.fn(),
        replaceTxSplits: vi.fn(),
        linkRefund: vi.fn(),
        createTransfer: vi.fn(),
    },
}));

const emptySnapshot = () => buildSnapshot({ accounts: [], groups: [], categories: [] });

describe("demo snapshot", () => {
    it("isolates preview edits from the public artifact and persistent import", () => {
        const preview = createDemoView();
        const split = preview.transactions.find((t) => (t.splits?.length ?? 0) > 0)!;
        expect(split.splits!.map((p) => p.amount)).toEqual([-60001, -40000]);
        split.splits![0]!.amount = 0;
        expect(createDemoView()).toEqual(demoSnapshot);
        expect(preview).not.toEqual(demoSnapshot);
    });
    it("keeps three years of budgets and exact timestamps", () => {
        expect(demoSnapshot.budgets).toHaveLength(259);
        expect(
            demoSnapshot.transactions.filter((t) => t.source === "import").map((t) => t.date),
        ).toEqual(["2026-05-05T10:00:00", "2026-05-06T11:00:00"]);
        expect(demoSnapshot.transactions.some((t) => t.hidden === true)).toBe(false);
    });
    it("does not overdraw the cash account", () => {
        const cash = demoSnapshot.accounts.find((account) => account.type === "cash");
        if (!cash) throw new Error("demo cash account is missing");

        const balance =
            (cash.openingBalance ?? 0) +
            demoSnapshot.transactions
                .filter((transaction) => transaction.accountId === cash.id)
                .reduce((total, transaction) => total + transaction.amount, 0);

        expect(balance).toBeGreaterThanOrEqual(0);
    });
});

beforeEach(() => {
    vi.clearAllMocks();
    let nextId = 1000;
    vi.mocked(api.createAccount).mockImplementation(async () => ({ id: nextId++ }));
    vi.mocked(api.createGroup).mockImplementation(async () => ({ id: nextId++ }));
    vi.mocked(api.createCategory).mockImplementation(async () => ({ id: nextId++ }));
    vi.mocked(api.patchAccount).mockResolvedValue({});
    vi.mocked(api.bulkBudgets).mockResolvedValue({});
    vi.mocked(api.importCommit).mockResolvedValue({ inserted: 3, skipped: 1 });
    vi.mocked(api.createTransfer).mockResolvedValue({ transferId: "demo" });
    vi.mocked(api.transactions).mockResolvedValue({ rows: [], total: 0 });
    vi.mocked(api.hiddenTx).mockResolvedValue({ rows: [], total: 0 });
});

describe("replayLinks", () => {
    it("leaves a refund unlinked when its original has two imported matches", async () => {
        const original = makeTx(1, { refundIds: [2] });
        const refund = makeTx(2, { refundOfId: 1, categoryId: null, amount: 500 });
        const rows = [original, original, refund].map((t, i) =>
            makeTx(10 + i, {
                description: t.description,
                amount: t.amount,
                source: "import",
                categoryId: null,
            }),
        );
        const linkRefund = vi.spyOn(api, "linkRefund");
        const transactions = demoSnapshot.transactions;
        try {
            demoSnapshot.transactions = [original, refund, makeTx(3)];
            await replayLinks(rows, new Map([[1, 1]]), new Map());
            expect(linkRefund).not.toHaveBeenCalled();
        } finally {
            demoSnapshot.transactions = transactions;
        }
    });

    it("restores comments, splits and refunds using the imported row and category IDs", async () => {
        const rows = demoSnapshot.transactions
            .filter((t) => [915, 916, 917, 922, 926].includes(t.id))
            .map((t) =>
                makeTx(t.id + 2000, {
                    accountId: 1000,
                    source: "import",
                    date: t.date.includes("T") ? t.date : `${t.date}T12:00:00`,
                    amount: t.amount,
                    description: t.description,
                    categoryId: null,
                    comment: "",
                }),
            );
        const categories = new Map([
            [5, 105],
            [3, 103],
        ]);

        const linkRefund = vi.spyOn(api, "linkRefund");
        await replayLinks(rows, new Map([[1, 1000]]), categories);

        expect(api.patchTx).toHaveBeenCalledWith(2916, { comment: "For Mum 🌷" });
        expect(api.replaceTxSplits).toHaveBeenCalledWith(2917, [
            { categoryId: 105, amount: -60001, comment: "" },
            { categoryId: 103, amount: -40000, comment: "" },
        ]);
        expect(linkRefund).toHaveBeenCalledTimes(2);
        expect(linkRefund).toHaveBeenCalledWith(2922, 2915);
        expect(linkRefund).toHaveBeenCalledWith(2926, 2915);
    });
});

describe("seedDemoData on an empty account", () => {
    it("creates every account, group and category, then budgets and imports", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(emptySnapshot());

        const res = await seedDemoData();

        expect(api.snapshot).toHaveBeenCalledWith({ light: true });

        expect(api.createAccount).toHaveBeenCalledTimes(demoSnapshot.accounts.length);
        for (const a of demoSnapshot.accounts) {
            expect(api.createAccount).toHaveBeenCalledWith(
                expect.objectContaining({ name: a.name, bankRef: `${datasetRef}:${a.id}` }),
            );
        }

        expect(api.createGroup).toHaveBeenCalledTimes(demoSnapshot.groups.length);
        expect(api.createCategory).toHaveBeenCalledTimes(demoSnapshot.categories.length);
        expect(api.patchAccount).toHaveBeenCalledTimes(2);
        expect(api.archiveGoal).toHaveBeenCalledTimes(1);

        expect(api.bulkBudgets).toHaveBeenCalledTimes(1);
        expect(vi.mocked(api.bulkBudgets).mock.calls[0]![0]).toHaveLength(
            demoSnapshot.budgets.length,
        );

        expect(api.importCommit).toHaveBeenCalledTimes(2);

        expect(res.imported).toBe(6);
        expect(res.skipped).toBe(2);
        expect(res.transfers).toBeGreaterThan(0);
    });

    it("passes plausible transaction rows to importCommit", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(emptySnapshot());
        await seedDemoData();

        const [rows, accountId] = vi.mocked(api.importCommit).mock.calls[0]!;
        expect(typeof accountId).toBe("number");
        expect(rows.length).toBeGreaterThan(0);
        for (const r of rows) {
            expect(r.date).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:00:00$/);
            expect(typeof r.amount).toBe("number");
            expect(r.currency).toBe(demoSnapshot.accounts[0]!.currency);
            expect(r).toHaveProperty("bankCategory");
            expect(r).toHaveProperty("mcc");
        }
    });

    it("creates a transfer for every demo transfer pair", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(emptySnapshot());
        const pairs = new Set(
            demoSnapshot.transactions
                .filter((t) => t.transferId != null && t.transferId !== "")
                .map((t) => t.transferId),
        );

        const res = await seedDemoData();

        expect(api.createTransfer).toHaveBeenCalledTimes(pairs.size);
        expect(res.transfers).toBe(pairs.size);
        const body = vi.mocked(api.createTransfer).mock.calls[0]![0];
        expect(body.date).toMatch(/T12:00:00$/);
        expect(body).toHaveProperty("fromAccountId");
        expect(body).toHaveProperty("toAccountId");
    });
});

describe("seedDemoData resuming a partial run", () => {
    it("refuses an unrelated group before creating accounts", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(
            buildSnapshot({ groups: [{ id: 7, name: "Demo · Home", kind: "expense" }] }),
        );
        await expect(seedDemoData()).rejects.toThrow("group name");
        expect(api.createAccount).not.toHaveBeenCalled();
    });
    it("skips all writes when a copy was completed", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(
            buildSnapshot({
                accounts: [{ id: 500, name: "Edited", bankRef: `${datasetRef}:complete` }],
            }),
        );
        expect(await seedDemoData()).toEqual({ imported: 0, skipped: 0, transfers: 0 });
        expect(api.patchAccount).not.toHaveBeenCalled();
        expect(api.bulkBudgets).not.toHaveBeenCalled();
        expect(api.importCommit).not.toHaveBeenCalled();
    });
    it("stops before writing when a previous dataset was partially imported", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(
            buildSnapshot({
                accounts: [{ id: 501, name: "Checking", bankRef: "monori-demo:1" }],
            }),
        );
        await expect(seedDemoData()).rejects.toThrow("older demo dataset");
        expect(api.createAccount).not.toHaveBeenCalled();
        expect(api.patchAccount).not.toHaveBeenCalled();
        expect(api.bulkBudgets).not.toHaveBeenCalled();
        expect(api.importCommit).not.toHaveBeenCalled();
    });

    it("preserves accounts already tagged with the demo bank ref instead of creating them", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(
            buildSnapshot({
                accounts: demoSnapshot.accounts.map((a) => ({
                    id: 500 + a.id,
                    name: a.name,
                    bankRef: `${datasetRef}:${a.id}`,
                })),
                groups: [],
                categories: [],
            }),
        );

        await seedDemoData();

        expect(api.patchAccount).toHaveBeenCalledWith(501, { bankRef: `${datasetRef}:complete` });
        expect(api.createAccount).not.toHaveBeenCalled();
    });

    it("reuses existing groups and categories by name and preserves edited budgets", async () => {
        const saved = demoSnapshot.budgets[0]!;
        vi.mocked(api.snapshot).mockResolvedValue(
            buildSnapshot({
                accounts: [{ id: 500, name: "Demo", bankRef: `${datasetRef}:1` }],
                groups: demoSnapshot.groups.map((g) => ({
                    ...g,
                    id: 700 + g.id,
                    name: `Demo · ${g.name}`,
                })),
                budgets: [{ ...saved, categoryId: 800 + saved.categoryId, amount: 123 }],
                categories: demoSnapshot.categories.map((c) => ({
                    id: 800 + c.id,
                    name: c.name,
                    groupId: 700 + c.groupId,
                })),
            }),
        );

        await seedDemoData();

        expect(api.createGroup).not.toHaveBeenCalled();
        expect(api.createCategory).not.toHaveBeenCalled();
        const [cells] = vi.mocked(api.bulkBudgets).mock.calls[0]!;
        expect(cells).toHaveLength(demoSnapshot.budgets.length - 1);
        expect(cells).not.toContainEqual({ ...saved, categoryId: 800 + saved.categoryId });
    });

    it("gives a new demo account a unique name when the name already exists", async () => {
        // A pre-existing account with the same display name but no demo bankRef
        // forces the unique-name branch.
        vi.mocked(api.snapshot).mockResolvedValue(
            buildSnapshot({
                accounts: demoSnapshot.accounts.map((a) => ({
                    id: 900 + a.id,
                    name: a.name,
                    bankRef: null,
                })),
                groups: [],
                categories: [],
            }),
        );

        await seedDemoData();

        expect(api.createAccount).toHaveBeenCalledTimes(demoSnapshot.accounts.length);
        for (const call of vi.mocked(api.createAccount).mock.calls) {
            expect(call[0].name).toMatch(/\(Demo \d+\)$/);
        }
    });

    it("does not recreate a transfer whose pair is already present", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(emptySnapshot());
        // createAccount returns ids matching the demo account id for easy mapping.
        vi.mocked(api.createAccount).mockImplementation(async ({ bankRef }) => {
            const demoId = Number(bankRef!.split(":").at(-1));
            return { id: demoId };
        });

        const pairs = new Map<string, { out?: Transaction; inn?: Transaction }>();
        for (const t of demoSnapshot.transactions) {
            if (t.transferId == null || t.transferId === "") continue;
            const p = pairs.get(t.transferId) ?? {};
            p[t.amount < 0 ? "out" : "inn"] = t;
            pairs.set(t.transferId, p);
        }
        const existingRows = [];
        for (const { out, inn } of pairs.values()) {
            if (!out || !inn) throw new Error("incomplete demo transfer pair");
            existingRows.push(
                makeTx(out.id, {
                    transferId: out.transferId,
                    accountId: out.accountId,
                    amount: -inn.amount,
                    date: `${out.date}T00:00:00`,
                    comment: out.comment,
                }),
                makeTx(inn.id, {
                    transferId: out.transferId,
                    accountId: inn.accountId,
                    amount: inn.amount,
                    date: `${inn.date}T00:00:00`,
                    comment: inn.comment,
                }),
            );
        }
        vi.mocked(api.transactions).mockResolvedValue({
            rows: existingRows,
            total: existingRows.length,
        });
        vi.mocked(api.hiddenTx).mockResolvedValue({ rows: [], total: 0 });

        const res = await seedDemoData();

        expect(api.createTransfer).not.toHaveBeenCalled();
        expect(res.transfers).toBe(0);
    });

    it("pages through visible and hidden transactions", async () => {
        vi.mocked(api.snapshot).mockResolvedValue(emptySnapshot());
        vi.mocked(api.transactions)
            .mockResolvedValueOnce({ rows: [makeTx(1), makeTx(2)], total: 3 })
            .mockResolvedValueOnce({ rows: [makeTx(3)], total: 3 });
        vi.mocked(api.hiddenTx).mockResolvedValueOnce({ rows: [makeTx(4)], total: 1 });

        await seedDemoData();

        expect(api.transactions).toHaveBeenCalledWith({ limit: 1000, offset: 0 });
        expect(api.transactions).toHaveBeenCalledWith({ limit: 1000, offset: 2 });
        expect(api.hiddenTx).toHaveBeenCalledWith(0);
    });
});
