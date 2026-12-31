import { ledgers, revisions } from "./engine/ledger.js";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Mock } from "vitest";
import { BudgetBasis, LedgerPage } from "../mfk/mfk_wasm.js";
import { cursors } from "./live.js";
import { api, readToken } from "./api.js";
import { openDemoSession } from "./demo/session.js";

const ok = (body: unknown = {}) => ({
    ok: true,
    headers: new Headers(),
    json: vi.fn().mockResolvedValue(body),
    blob: vi.fn().mockResolvedValue(new Blob(["x"])),
});

const requireString = (value: unknown): string => {
    if (typeof value !== "string") throw new Error("expected a string request body");
    return value;
};

const requireFormData = (value: unknown): FormData => {
    if (!(value instanceof FormData)) throw new Error("expected a multipart request body");
    return value;
};

const requireFile = (value: FormDataEntryValue | null): File => {
    if (!(value instanceof File)) throw new Error("expected a file form field");
    return value;
};

const userResponse = {
    id: 1,
    email: "user@example.com",
    createdAt: "2026-01-01T00:00:00",
    isAdmin: false,
    lastLogin: null,
    defaultAccountId: null,
};

const connectionResponse = {
    id: 1,
    bank: "bank",
    kind: "browser",
    status: "disconnected",
    lastSync: null,
    lastError: null,
    hasCredentials: true,
    createdAt: "2026-01-01T00:00:00",
    updatedAt: "2026-01-01T00:00:00",
};

const snapshotResponse = {
    accounts: [],
    groups: [],
    categories: [],
    transactions: [],
    transactionsTotal: 0,
    transfers: [],
    budgets: [],
    connections: [],
};

const recurringBody = {
    accountId: 1,
    categoryId: null,
    payee: "Rent",
    description: "",
    amount: -150000,
    frequency: "monthly",
    interval: 1,
    startDate: "2026-01-01",
    endDate: null,
    autoCreate: true,
} as const;

const responseFor = (url: string, method?: string): unknown => {
    if (url.startsWith("/api/transfers/from-transaction/")) return { transfer_id: "converted" };
    if (url.startsWith("/api/snapshot")) return snapshotResponse;
    if (url.startsWith("/api/transactions?")) return { total: 0, rows: [] };
    if (url.endsWith("/keyword-history"))
        return { token: "preview", current: 1, other: 2, conflicts: [], uncategorized: 3 };
    if (url.endsWith("/splits")) return { splits: [] };
    if (url.includes("/refund-suggestions")) return { rows: [] };
    if (url.endsWith("/refund") && method === "PUT")
        return { ok: true, refundOfId: 1, categoryId: 2 };
    if (url.endsWith("/refund") && method === "DELETE") return { ok: true, categoryId: 2 };
    if (url === "/api/recurring" && method === "POST") return { id: 7 };
    if (url === "/api/recurring" || url === "/api/recurring/process") {
        const row = { id: 7, ...recurringBody, nextDate: "2026-02-01", active: true };
        return {
            rows: [row],
            createdTransactionIds: method === "POST" ? [9] : [],
            dueReminders: [
                {
                    recurringId: 7,
                    dueDate: "2026-01-01",
                    snapshot: {
                        ...row,
                        autoCreate: false,
                        nextDate: "2026-01-01",
                        amount: -120000,
                    },
                },
            ],
            materializationTruncated: method === "POST",
        };
    }
    if (url === "/api/transactions/bulk") return { affected: 2 };
    if (url === "/api/budgets/bulk") return { set: 1 };
    if (url === "/api/accounts/1/reconciles") return [];
    if (url === "/api/accounts/1/reconcile") return { delta: 0 };
    if (url === "/api/fns-receipts") return [];
    if (url === "/api/transfers/suggestions?reviewAccounts=true")
        return { rows: [], transactions: [] };
    if (url === "/api/transfers/detect") return { merged: [], suggested: 0 };
    if (url.endsWith("/with-legs")) return { deleted: 2 };
    if (url === "/api/transfers" || url === "/api/transfers/link") return { transfer_id: "t" };
    if (url === "/api/import/preview") return { rows: [], errors: [] };
    if (url === "/api/import/duplicates") return { duplicates: [], predictions: [] };
    if (url === "/api/import/commit")
        return { inserted: 0, skipped: 0, transfersMerged: 0, transfersSuggested: 0 };
    if (url === "/api/import/workbook/preview")
        return {
            groups: 0,
            categories: 0,
            transactions: 0,
            transactionsByYear: {},
            budgetCells: 0,
            accountSlots: [],
            warnings: [],
            errors: [],
            budgetConflicts: 0,
        };
    if (url === "/api/import/workbook/commit")
        return {
            groupsCreated: 0,
            categoriesCreated: 0,
            inserted: 0,
            skipped: 0,
            batches: [],
            budgetsWritten: 0,
            budgetsSkipped: 0,
            warnings: [],
            errors: [],
            cardTailsBound: 0,
        };
    if (url === "/api/connections/available") return [];
    if (["/api/connections", "/api/connections/7"].includes(url)) return connectionResponse;
    if (url.endsWith("/sync") || url.endsWith("/sms"))
        return {
            status: "connected",
            inserted: 0,
            skipped: 0,
            accounts: [],
            dateFrom: null,
            dateTo: null,
            unmappedTails: [],
        };
    if (url.endsWith("/cancel")) return { cancelled: 1 };
    if (url === "/api/connections/1") return { deleted: 1 };
    if (url === "/api/auth/token") return { access_token: "token", token_type: "bearer" };
    if (url.startsWith("/api/auth/")) return userResponse;
    if (url === "/api/admin/overview")
        return {
            totals: { users: 0, transactions: 0, accounts: 0, connections: 0 },
            dbSizeBytes: 0,
            newUsers7d: 0,
            newUsers30d: 0,
            activeUsers7d: 0,
            registrations: [],
        };
    if (url === "/api/admin/users") return [];
    if (url === "/api/admin/users/1" && method !== "DELETE")
        return {
            user: userResponse,
            accounts: [],
            recentTransactions: [],
            featureUsage: [],
            recentLogins: [],
        };
    if (url.startsWith("/api/admin/users/1/transactions?")) return [];
    if (url === "/api/admin/users/1/transactions/delete") return { deleted: 1 };
    if (url === "/api/admin/activity") return { features: [], daily: [], recentLogins: [] };
    if (url === "/api/admin/sql")
        return { kind: "read", columns: [], rows: [], rowCount: 0, truncated: false, elapsedMs: 0 };
    if (url === "/api/budgets/copy") return { copied: 0, budgets: [] };
    if (
        url === "/api/transactions" ||
        url === "/api/accounts" ||
        url === "/api/categories" ||
        url === "/api/groups"
    )
        return { id: 7 };
    return { ok: true };
};

/** Every JSON endpoint, as [label, call, expected url, expected method, expected body]. */
type Endpoint = [string, () => Promise<unknown>, string, string | undefined, unknown];

const ENDPOINTS: Endpoint[] = [
    [
        "snapshot",
        () => api.snapshot({ light: true, limit: 5 }),
        "/api/snapshot?light=1&limit=5",
        undefined,
        undefined,
    ],
    [
        "transactions",
        () => api.transactions({ limit: 2, offset: 3 }),
        "/api/transactions?limit=2&offset=3",
        undefined,
        undefined,
    ],
    [
        "putBudget",
        () => api.putBudget({ categoryId: 1, year: 2026, month: 1, amount: 10 }),
        "/api/budgets",
        "PUT",
        { categoryId: 1, year: 2026, month: 1, amount: 10 },
    ],
    [
        "bulkTransactions",
        () => api.bulkTransactions("delete", [1, 2], [null, null]),
        "/api/transactions/bulk",
        "POST",
        { action: "delete", ids: [1, 2], expected: [null, null] },
    ],
    [
        "bulkBudgets",
        () => api.bulkBudgets([{ categoryId: 1, year: 2026, month: 1, amount: 10 }]),
        "/api/budgets/bulk",
        "POST",
        { cells: [{ categoryId: 1, year: 2026, month: 1, amount: 10 }] },
    ],
    [
        "copyBudgetYear",
        () => api.copyBudgetYear(2027, 2028),
        "/api/budgets/copy",
        "POST",
        { fromYear: 2027, toYear: 2028 },
    ],
    [
        "hiddenTx",
        () => api.hiddenTx(20),
        "/api/transactions?hidden=true&limit=1000&offset=20",
        undefined,
        undefined,
    ],
    [
        "createTx",
        () => api.createTx({ date: "2026-01-01", accountId: 1, amount: 17, description: "Coffee" }),
        "/api/transactions",
        "POST",
        { date: "2026-01-01", accountId: 1, amount: 17, description: "Coffee" },
    ],
    [
        "patchTx",
        () => api.patchTx(1, { categoryId: 2 }),
        "/api/transactions/1",
        "PATCH",
        { categoryId: 2 },
    ],
    [
        "replaceTxSplits",
        () =>
            api.replaceTxSplits(1, [
                { categoryId: 1, amount: 5, comment: "" },
                { categoryId: 2, amount: 6, comment: "" },
            ]),
        "/api/transactions/1/splits",
        "PUT",
        {
            parts: [
                { categoryId: 1, amount: 5, comment: "" },
                { categoryId: 2, amount: 6, comment: "" },
            ],
        },
    ],
    ["deleteTx", () => api.deleteTx(1), "/api/transactions/1", "DELETE", undefined],
    ["recurring", () => api.recurring(), "/api/recurring", undefined, undefined],
    ["processRecurring", () => api.processRecurring(), "/api/recurring/process", "POST", undefined],
    [
        "createRecurring",
        () => api.createRecurring(recurringBody),
        "/api/recurring",
        "POST",
        recurringBody,
    ],
    [
        "updateRecurring",
        () => api.updateRecurring(7, recurringBody),
        "/api/recurring/7",
        "PUT",
        recurringBody,
    ],
    [
        "acknowledgeReminder",
        () => api.acknowledgeReminder(7, "2026-01-01"),
        "/api/recurring/7/reminders/2026-01-01",
        "DELETE",
        undefined,
    ],
    ["deleteRecurring", () => api.deleteRecurring(7), "/api/recurring/7", "DELETE", undefined],
    [
        "refundSuggestions",
        () => api.refundSuggestions(2),
        "/api/transactions/2/refund-suggestions",
        undefined,
        undefined,
    ],
    [
        "all eligible refund purchases",
        () => api.refundSuggestions(2, true),
        "/api/transactions/2/refund-suggestions?include_all=true",
        undefined,
        undefined,
    ],
    [
        "split refund suggestions",
        () => api.refundSuggestions(2, true, "part-1"),
        "/api/transactions/2/refund-suggestions?include_all=true&source_uid=part-1",
        undefined,
        undefined,
    ],
    [
        "link split refund",
        () =>
            api.linkRefund(2, 1, "target", {
                id: 3,
                uid: "source",
                categoryId: 5,
                amount: 400,
                comment: "Return",
            }),
        "/api/transactions/2/refund",
        "PUT",
        { originalId: 1, partUid: "target", sourceUid: "source", sourceAmount: 400 },
    ],
    [
        "linkRefund",
        () => api.linkRefund(2, 1),
        "/api/transactions/2/refund",
        "PUT",
        { originalId: 1 },
    ],
    ["unlinkRefund", () => api.unlinkRefund(2), "/api/transactions/2/refund", "DELETE", undefined],
    [
        "createAccount",
        () => api.createAccount({ name: "Card" }),
        "/api/accounts",
        "POST",
        { name: "Card" },
    ],
    [
        "patchAccount",
        () => api.patchAccount(1, { name: "Cash" }),
        "/api/accounts/1",
        "PATCH",
        { name: "Cash" },
    ],
    [
        "deleteAccount",
        () => api.deleteAccount(1, 2),
        "/api/accounts/1?reassignTo=2",
        "DELETE",
        undefined,
    ],
    [
        "reorderAccounts",
        () => api.reorderAccounts([2, 1]),
        "/api/accounts/reorder",
        "POST",
        { ids: [2, 1] },
    ],
    [
        "reconcileAccount",
        () => api.reconcileAccount(1, 50),
        "/api/accounts/1/reconcile",
        "POST",
        { actualBalance: 50 },
    ],
    [
        "createTransfer",
        () =>
            api.createTransfer({
                fromAccountId: 1,
                toAccountId: 2,
                amount: 10,
                date: "2026-01-01",
            }),
        "/api/transfers",
        "POST",
        { fromAccountId: 1, toAccountId: 2, amount: 10, date: "2026-01-01" },
    ],
    [
        "convertToTransfer",
        () => api.convertToTransfer(42, 7),
        "/api/transfers/from-transaction/42",
        "POST",
        { accountId: 7 },
    ],
    ["splitTransfer", () => api.splitTransfer("t"), "/api/transfers/t", "DELETE", undefined],
    [
        "deleteTransferWithLegs",
        () => api.deleteTransferWithLegs("t"),
        "/api/transfers/t/with-legs",
        "DELETE",
        undefined,
    ],
    [
        "linkTransfer",
        () => api.linkTransfer({ outTxId: 1, inTxId: 2 }),
        "/api/transfers/link",
        "POST",
        { outTxId: 1, inTxId: 2 },
    ],
    [
        "outstandingReceipts",
        () => api.outstandingReceipts(),
        "/api/fns-receipts",
        undefined,
        undefined,
    ],
    [
        "transferSuggestions",
        () => api.transferSuggestions(),
        "/api/transfers/suggestions?reviewAccounts=true",
        undefined,
        undefined,
    ],
    [
        "dismissTransferSuggestion",
        () => api.dismissTransferSuggestion({ outTxId: 1, inTxId: 2 }),
        "/api/transfers/suggestions/dismiss",
        "POST",
        { outTxId: 1, inTxId: 2 },
    ],
    ["detectTransfers", () => api.detectTransfers(), "/api/transfers/detect", "POST", undefined],
    [
        "createCategory",
        () => api.createCategory({ name: "Food", groupId: 1 }),
        "/api/categories",
        "POST",
        { name: "Food", groupId: 1 },
    ],
    [
        "patchCategory",
        () => api.patchCategory(1, { name: "Home" }),
        "/api/categories/1",
        "PATCH",
        { name: "Home" },
    ],
    [
        "keywordHistory",
        () => api.keywordHistory(1),
        "/api/categories/1/keyword-history",
        "POST",
        {},
    ],
    [
        "keywordHistory apply",
        () => api.keywordHistory(1, { token: "preview", overwrite: true }),
        "/api/categories/1/keyword-history",
        "POST",
        { token: "preview", overwrite: true },
    ],
    ["archiveGoal", () => api.archiveGoal(7), "/api/categories/7/archive-goal", "POST", {}],
    ["deleteCategory", () => api.deleteCategory(1), "/api/categories/1", "DELETE", undefined],
    // the merge target goes in the body, not the path — swapping them silently
    // merges the wrong way round
    [
        "mergeCategory",
        () => api.mergeCategory(1, 2),
        "/api/categories/1/merge",
        "POST",
        { into: 2 },
    ],
    [
        "reorderCategories",
        () => api.reorderCategories([1]),
        "/api/categories/reorder",
        "POST",
        { ids: [1] },
    ],
    [
        "createGroup",
        () => api.createGroup({ name: "Living", kind: "expense" }),
        "/api/groups",
        "POST",
        { name: "Living", kind: "expense" },
    ],
    [
        "patchGroup",
        () => api.patchGroup(1, { name: "Home" }),
        "/api/groups/1",
        "PATCH",
        { name: "Home" },
    ],
    ["deleteGroup", () => api.deleteGroup(1), "/api/groups/1", "DELETE", undefined],
    ["reorderGroups", () => api.reorderGroups([1]), "/api/groups/reorder", "POST", { ids: [1] }],
    [
        "importPreview",
        () => api.importPreview("rows"),
        "/api/import/preview",
        "POST",
        { text: "rows", accountId: null },
    ],
    [
        "importDuplicates",
        () => api.importDuplicates([{ date: "2024-01-01", amount: 11 }]),
        "/api/import/duplicates",
        "POST",
        { rows: [{ date: "2024-01-01", amount: 11 }] },
    ],
    [
        "importCommit",
        () => api.importCommit([{ id: 3 }]),
        "/api/import/commit",
        "POST",
        { rows: [{ id: 3 }], accountId: null },
    ],
    [
        "connectionsAvailable",
        () => api.connectionsAvailable(),
        "/api/connections/available",
        undefined,
        undefined,
    ],
    [
        "createConnection",
        () => api.createConnection({ bank: "bank", kind: "browser", credentials: {} }),
        "/api/connections",
        "POST",
        { bank: "bank", kind: "browser", credentials: {} },
    ],
    [
        "updateCredentials",
        () => api.updateCredentials(7, { consent: "yes" }),
        "/api/connections/7",
        "PATCH",
        { credentials: { consent: "yes" } },
    ],
    ["deleteConnection", () => api.deleteConnection(1), "/api/connections/1", "DELETE", undefined],
    [
        "syncConnection period",
        () => api.syncConnection(1, { kind: "custom", start: "2024-02-29", end: "2024-03-01" }),
        "/api/connections/1/sync",
        "POST",
        { period: { kind: "custom", start: "2024-02-29", end: "2024-03-01" } },
    ],
    [
        "sync only the selected account",
        () =>
            api.syncConnection(
                1,
                { kind: "custom", start: "2024-02-29", end: "2024-03-01" },
                undefined,
                18,
            ),
        "/api/connections/1/sync",
        "POST",
        { accountId: 18, period: { kind: "custom", start: "2024-02-29", end: "2024-03-01" } },
    ],
    [
        "answer scoped challenge",
        () => api.submitConnectionSms(1, "1234", "question"),
        "/api/connections/1/sms",
        "POST",
        { code: "1234", challengeId: "question" },
    ],
    ["syncConnection", () => api.syncConnection(1), "/api/connections/1/sync", "POST", undefined],
    [
        "submitConnectionSms",
        () => api.submitConnectionSms(1, "1234"),
        "/api/connections/1/sms",
        "POST",
        { code: "1234" },
    ],
    [
        "cancelConnectionSync",
        () => api.cancelConnectionSync(1),
        "/api/connections/1/cancel",
        "POST",
        undefined,
    ],
    [
        "authRegister",
        () => api.authRegister("a@b.c", "pw"),
        "/api/auth/register",
        "POST",
        { email: "a@b.c", password: "pw" },
    ],
    [
        "reconcileHistory",
        () => api.reconcileHistory(1),
        "/api/accounts/1/reconciles",
        undefined,
        undefined,
    ],
    ["adminOverview", () => api.adminOverview(), "/api/admin/overview", undefined, undefined],
    ["adminUsers", () => api.adminUsers(), "/api/admin/users", undefined, undefined],
    ["adminUserDetail", () => api.adminUserDetail(1), "/api/admin/users/1", undefined, undefined],
    [
        "adminUserTransactions",
        () => api.adminUserTransactions(1, { limit: 2, offset: 3 }),
        "/api/admin/users/1/transactions?limit=2&offset=3",
        undefined,
        undefined,
    ],
    [
        "adminDeleteUserTransactions",
        () => api.adminDeleteUserTransactions(1, [2]),
        "/api/admin/users/1/transactions/delete",
        "POST",
        { ids: [2] },
    ],
    [
        "authPatchMe",
        () => api.authPatchMe({ defaultAccountId: 3 }),
        "/api/auth/me",
        "PATCH",
        { defaultAccountId: 3 },
    ],
    ["adminActivity", () => api.adminActivity(), "/api/admin/activity", undefined, undefined],
    [
        "adminSql",
        () => api.adminSql("select 1", true, true),
        "/api/admin/sql",
        "POST",
        { sql: "select 1", confirmWrite: true, dryRun: true },
    ],
    ["adminDeleteUser", () => api.adminDeleteUser(1), "/api/admin/users/1", "DELETE", undefined],
];

describe("api", () => {
    type FetchOptions = {
        method?: string;
        headers: Record<string, string>;
        body?: string | FormData | URLSearchParams;
    };
    type TestFetch = (url: string, options: FetchOptions) => Promise<unknown>;
    let fetch: Mock<TestFetch>;
    beforeEach(() => {
        const values = new Map<string, string>();
        vi.stubGlobal("localStorage", {
            getItem: (key: string) => values.get(key) ?? null,
            setItem: (key: string, value: string) => values.set(key, value),
            removeItem: (key: string) => values.delete(key),
            clear: () => values.clear(),
        });
        fetch = vi
            .fn<TestFetch>()
            .mockImplementation(async (url, options) => ok(responseFor(url, options.method)));
        vi.stubGlobal("fetch", fetch);
    });
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    function bootstrapFrame(start = new Date().getFullYear() - 1) {
        const year = new Date().getFullYear();
        const metadata = new TextEncoder().encode(
            JSON.stringify({
                accounts: [],
                categories: [],
                groups: [],
                budgets: [],
                connections: [],
                transactionsTotal: 12,
                first: year - 1,
                last: year,
                start,
                counts: { usage: 1 },
                year,
            }),
        );
        const months = start === year ? 12 : 24;
        const table = [1n, 0n, 0n, ...Array<bigint>(months * 6).fill(0n)];
        table[3] = -901n;
        table[3 + (months - 12) * 6] = 123456789012345n;
        const frame = new Uint8Array(16 + metadata.length + table.length * 8 + 4);
        frame.set(new TextEncoder().encode("MBV2"));
        const bytes = new DataView(frame.buffer);
        bytes.setUint32(4, metadata.length, true);
        bytes.setUint32(8, table.length * 8, true);
        bytes.setUint32(12, 4, true);
        frame.set(metadata, 16);
        table.forEach((value, i) => bytes.setBigInt64(16 + metadata.length + i * 8, value, true));
        frame.set([0, 255, 42, 128], frame.length - 4);
        return frame;
    }

    it("decodes the initial and carry-in year without initializing WASM", async () => {
        fetch.mockResolvedValueOnce(new Response(bootstrapFrame()));
        const snapshot = await api.snapshot({ budgetFloor: 2020 });
        const year = new Date().getFullYear();
        expect(fetch.mock.calls.at(-1)?.[0]).toBe(`/api/budgets/view?floor=2020&year=${year}`);
        expect(snapshot.budgetView?.initial?.year).toBe(year);
        expect(snapshot.budgetView?.initial?.results.size).toBe(2);
        expect(snapshot.budgetView?.initial?.results.get(year - 1)?.income[0]).toBe(-901);
        expect(snapshot.budgetView?.initial?.results.get(year)?.income[0]).toBe(123456789012345);
        expect(snapshot.budgetView?.packet).toEqual(Uint8Array.of(0, 255, 42, 128));
    });

    it("decodes a first year without inventing a preceding year", async () => {
        const year = new Date().getFullYear();
        fetch.mockResolvedValueOnce(new Response(bootstrapFrame(year)));
        const snapshot = await api.snapshot({ budgetFloor: year });
        expect([...snapshot.budgetView!.initial!.results.keys()]).toEqual([year]);
    });

    it("rejects a header-only initial table starting after the requested year", async () => {
        const source = bootstrapFrame(new Date().getFullYear() + 1);
        const metadataSize = new DataView(source.buffer).getUint32(4, true);
        const frame = new Uint8Array(16 + metadataSize + 24 + 4);
        frame.set(source.subarray(0, 16 + metadataSize + 24));
        new DataView(frame.buffer).setUint32(8, 24, true);
        frame.set(source.subarray(-4), frame.length - 4);
        fetch.mockResolvedValueOnce(new Response(frame));
        await expect(api.snapshot({ budgetFloor: 2020 })).rejects.toThrow(
            "Invalid budget view year",
        );
    });

    it.each([
        "short",
        "header",
        "metadata",
        "table",
        "packet",
        "version",
        "unsafe",
        "shape",
        "year",
        "utf8",
        "trailing",
    ])("rejects malformed bootstrap %s before publishing a snapshot", async (fault) => {
        let frame = bootstrapFrame();
        const bytes = new DataView(frame.buffer);
        const start = 16 + bytes.getUint32(4, true);
        if (fault === "short") frame = frame.slice(0, 7);
        if (fault === "header") frame = frame.slice(0, 12);
        if (fault === "metadata") bytes.setUint32(4, frame.length, true);
        if (fault === "table") {
            bytes.setUint32(8, bytes.getUint32(8, true) + 1, true);
            bytes.setUint32(12, 3, true);
        }
        if (fault === "packet") {
            bytes.setUint32(12, 0, true);
            frame = frame.slice(0, -4);
        }
        if (fault === "trailing") {
            const longer = new Uint8Array(frame.length + 1);
            longer.set(frame);
            frame = longer;
        }
        if (fault === "utf8") {
            const text = new TextDecoder().decode(frame.subarray(16, start));
            frame[16 + text.indexOf('"usage"') + 1] = 255;
        }
        if (fault === "version") bytes.setUint32(0, 0);
        if (fault === "unsafe") bytes.setBigInt64(start + 24, 9007199254740992n, true);
        if (fault === "shape") bytes.setBigInt64(start + 8, 1n, true);
        if (fault === "year") {
            const text = new TextDecoder().decode(frame.subarray(16, start));
            frame.set(
                new TextEncoder().encode(
                    text.replace(`\"year\":${new Date().getFullYear()}`, '\"year\":1000'),
                ),
                16,
            );
        }
        fetch.mockResolvedValueOnce(new Response(frame));
        await expect(api.snapshot({ budgetFloor: 2020 })).rejects.toThrow();
    });

    it("decodes editor metadata and retains the exact packet and live cursor", async () => {
        const metadata = new TextEncoder().encode(
            JSON.stringify({
                accounts: [],
                categories: [],
                groups: [],
                connections: [],
                budgets: [],
                transactionsTotal: 12,
                first: 2018,
                last: 2027,
                start: 2017,
                counts: { 3: 2 },
            }),
        );
        const frame = new Uint8Array(8 + metadata.length + 4);
        frame.set(new TextEncoder().encode("MBV1"));
        new DataView(frame.buffer).setUint32(4, metadata.length, true);
        frame.set(metadata, 8);
        frame.set([0, 255, 42, 128], 8 + metadata.length);
        fetch.mockResolvedValueOnce(
            new Response(frame, { headers: { "X-Monori-Cursor": "next" } }),
        );
        const snapshot = await api.snapshot({ budgetFloor: 2020 });
        expect(cursors.get(snapshot)).toBe("next");
        expect(snapshot.budgetView?.packet).toEqual(Uint8Array.of(0, 255, 42, 128));
        expect(snapshot.transactions).toEqual([]);
        expect(snapshot.transactionsTotal).toBe(12);
        expect(snapshot.budgetView?.counts).toEqual({ 3: 2 });
        frame[0] = 0;
        fetch.mockResolvedValueOnce(new Response(frame));
        await expect(api.snapshot({ budgetFloor: 2020 })).rejects.toThrow("Invalid budget view");
        fetch.mockResolvedValueOnce(new Response(null, { status: 503 }));
        await expect(api.snapshot({ budgetFloor: 2020 })).rejects.toThrow("503");
        for (const status of [404, 422]) {
            fetch.mockResolvedValueOnce(new Response(null, { status }));
            expect(await api.snapshot({ budgetFloor: 2020, light: true })).toEqual(
                snapshotResponse,
            );
            expect(fetch.mock.calls.at(-1)?.[0]).toBe("/api/snapshot?light=1");
        }
    });

    it("passes the native MFKB v3 packet directly to WASM and keeps API errors", async () => {
        localStorage.setItem("monori_token", "basis-user");
        const packet = Uint8Array.of(
            77,
            70,
            75,
            66,
            3,
            4,
            240,
            251,
            2,
            3,
            82,
            85,
            66,
            1,
            1,
            49,
            1,
            1,
            1,
            50,
            1,
            49,
            0,
            0,
            0,
            0,
            0,
        );
        fetch.mockResolvedValueOnce({ ok: true, arrayBuffer: async () => packet.buffer });
        const basis = new BudgetBasis(await api.budgetBasis("2026-01"));
        expect(fetch).toHaveBeenCalledWith("/api/budgets/basis?floor=2026-01", {
            headers: { Authorization: "Bearer basis-user" },
        });
        expect([...basis.table("2026-01", [2n, 2026n, 1n, 123n])]).toEqual([
            1n,
            1n,
            1n,
            2n,
            1n,
            123n,
            0n,
            123n,
            0n,
            123n,
            0n,
            123n,
            0n,
            0n,
            -123n,
            123n,
            0n,
            0n,
        ]);
        basis.free();
        fetch.mockResolvedValueOnce({
            ok: false,
            status: 422,
            json: async () => ({ detail: "currency_mismatch" }),
        });
        await expect(api.budgetBasis("2026-01")).rejects.toThrow("currency_mismatch");
    });

    // Load the endpoint table and its response validators together, as on a fresh page.
    const freshClient = async () => {
        vi.resetModules();
        return (await import("./api.js")).api;
    };

    it("creates and resolves private transaction links", async () => {
        fetch
            .mockResolvedValueOnce(ok({ link: "selection" }))
            .mockResolvedValueOnce(ok({ ids: [3, 4], size: 2 }));
        const client = await freshClient();
        const { link } = await client.createTransactionLink([3, 4]);
        expect(fetch).toHaveBeenCalledWith(
            "/api/transaction-links",
            expect.objectContaining({ method: "POST", body: JSON.stringify({ ids: [3, 4] }) }),
        );
        expect(await client.resolveTransactionLink(link)).toEqual({ ids: [3, 4], size: 2 });
        expect(fetch.mock.calls[1]?.[0]).toBe("/api/transaction-links/selection");
    });

    it("creates and revokes MCP credentials with the signed-in session", async () => {
        localStorage.setItem("monori_token", "session");
        fetch.mockResolvedValueOnce(ok({ token: "personal" }));
        expect(await api.rotateMcpToken()).toEqual({ token: "personal" });
        const headers = { Authorization: "Bearer session" };
        expect(fetch).toHaveBeenLastCalledWith("/api/mcp-token", { method: "POST", headers });
        await api.revokeMcpToken();
        expect(fetch).toHaveBeenLastCalledWith("/api/mcp-token", { method: "DELETE", headers });
        fetch.mockResolvedValueOnce({ ok: false });
        await expect(api.revokeMcpToken()).rejects.toThrow("Could not revoke MCP access");
        fetch.mockResolvedValueOnce(ok({}));
        await expect(api.rotateMcpToken()).rejects.toThrow();
    });

    it("returns validated history counts and rejects incomplete previews", async () => {
        const client = await freshClient();
        expect(await client.keywordHistory(1)).toEqual({
            token: "preview",
            current: 1,
            other: 2,
            conflicts: [],
            uncategorized: 3,
        });
        fetch.mockResolvedValueOnce(ok({ token: "incomplete" }));
        await expect(client.keywordHistory(1)).rejects.toThrow();
    });

    it("requests an uncached PNG preview and rejects non-image responses", async () => {
        const client = await freshClient();
        const signal = new AbortController().signal;
        const response = ok();
        response.headers.set("content-type", "Image/PNG; charset=binary");
        fetch.mockResolvedValueOnce(response).mockResolvedValueOnce(ok());
        expect(await client.browserPreview(7, "current-run", signal)).toBeInstanceOf(Blob);
        expect(fetch).toHaveBeenCalledWith(
            "/api/connections/7/sync/preview-image",
            expect.objectContaining({
                method: "POST",
                cache: "no-store",
                signal,
                headers: { "X-Sync-Run-Id": "current-run" },
            }),
        );
        await expect(client.browserPreview(7, "current-run", signal)).rejects.toThrow(
            "Browser preview unavailable",
        );
    });

    it("retries a starting browser without resubmitting the sync", async () => {
        const client = await freshClient();
        const response = ok();
        response.headers.set("content-type", "image/png");
        fetch
            .mockResolvedValueOnce(new Response(null, { status: 409 }))
            .mockResolvedValueOnce(response);
        await client.browserPreview(7, "request:fixture", new AbortController().signal);
        expect(fetch).toHaveBeenCalledTimes(2);
        expect(fetch.mock.calls[0]).toEqual(fetch.mock.calls[1]);
    });

    it("previews dates without reserving a request and reports missing sources", async () => {
        const client = await freshClient();
        const period = { kind: "incremental" } as const;
        const rows = [{ accountId: 1, requested: { start: "2024-02-29", end: "2024-03-01" } }];
        fetch.mockResolvedValueOnce(ok(rows));
        expect(await client.previewSync(7, period)).toEqual(rows);
        expect(fetch).toHaveBeenCalledWith("/api/connections/7/sync/preview", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ period }),
        });
        fetch.mockResolvedValueOnce(ok(rows));
        expect(await client.previewSync(7, period, 1)).toEqual(rows);
        expect(fetch).toHaveBeenLastCalledWith(
            "/api/connections/7/sync/preview",
            expect.objectContaining({ body: JSON.stringify({ period, accountId: 1 }) }),
        );
        fetch.mockResolvedValueOnce({
            ...ok({ detail: { reason: "missing_baseline", accountIds: [1, 3] } }),
            ok: false,
            status: 409,
        });
        await expect(client.previewSync(7, period)).rejects.toThrow(/#1, #3/);
        fetch.mockResolvedValueOnce(
            ok([{ accountId: 1, requested: { start: "2024-03-01", end: "2024-02-29" } }]),
        );
        await expect(client.previewSync(7, period)).rejects.toThrow();
        fetch.mockResolvedValueOnce(ok([{ accountId: 1, requested: null }]));
        await expect(client.previewSync(7, period)).rejects.toThrow();
    });
    it("accepts one-day gaps alongside covered sources and multiple delivered windows", async () => {
        const client = await freshClient();
        const requested = { start: "2024-02-29", end: "2024-02-29" };
        const period = { kind: "next_gap", ...requested } as const;
        const preview = [
            { accountId: 1, requested: null },
            { accountId: 2, requested },
        ];
        const periods = [
            { accountId: 2, requested, outcome: "empty" },
            { accountId: 3, requested, outcome: "partial" },
        ];
        const complete = {
            status: "connected",
            inserted: 0,
            skipped: 0,
            accounts: [],
            dateFrom: null,
            dateTo: null,
            unmappedTails: [],
            periods,
        };
        fetch
            .mockResolvedValueOnce(ok(preview))
            .mockResolvedValueOnce(ok(complete))
            .mockResolvedValueOnce(ok(complete));
        expect(await client.previewSync(7, period)).toEqual(preview);
        expect(await client.syncConnection(7, period)).toEqual(complete);
        expect(await client.backgroundSync(7, { period, key: undefined })).toEqual(complete);
        for (const [, options] of fetch.mock.calls) {
            expect(options.headers).toStrictEqual({ "Content-Type": "application/json" });
            expect(options.body).toBe(JSON.stringify({ period }));
        }
        fetch.mockResolvedValueOnce(ok({ ...complete, periods: [] }));
        await expect(client.syncConnection(7, period)).rejects.toThrow();
    });
    it("accepts final source and window counters equal to their totals", async () => {
        const client = await freshClient();
        const final = {
            runId: "a0000000-1234-4abc-8123-123456789abc",
            stage: "completed",
            sourceCount: 2,
            committedSources: 2,
            inserted: 0,
            skipped: 0,
            windows: {
                total: 3,
                committed: 3,
                last: {
                    accountId: 2,
                    requested: { start: "2024-02-29", end: "2024-02-29" },
                    outcome: "empty",
                },
            },
        };
        fetch.mockResolvedValueOnce(ok(final));
        expect(await client.syncProgress(7)).toEqual(final);
    });
    it("validates schedule status and sends only the selected interval", async () => {
        const client = await freshClient();
        const path = "/api/connections/7/sync/schedule";
        const status = {
            hours: 12,
            timezone: "UTC",
            enabled: true,
            outcome: "scheduled",
            nextAt: "2026-03-01T10:00:00Z",
        };
        fetch
            .mockResolvedValueOnce(ok(null))
            .mockResolvedValueOnce(ok(status))
            .mockResolvedValueOnce({ status: 204, ok: true })
            .mockResolvedValueOnce(ok({ ...status, nextAt: null }))
            .mockResolvedValueOnce(ok({ ...status, hours: 3 }))
            .mockResolvedValueOnce(ok({ ...status, nextAt: undefined }))
            .mockResolvedValueOnce(ok({ ...status, enabled: false }))
            .mockResolvedValueOnce({ ...ok({ detail: "not found" }), ok: false, status: 404 });
        expect(await client.syncSchedule(7)).toBeNull();
        expect(await client.setSyncSchedule(7, 12)).toEqual(status);
        expect(fetch).toHaveBeenLastCalledWith(path, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: '{"hours":12}',
        });
        await client.deleteSyncSchedule(7);
        expect(fetch).toHaveBeenLastCalledWith(path, { method: "DELETE", headers: {} });
        await expect(client.syncSchedule(7)).rejects.toThrow();
        await expect(client.syncSchedule(7)).rejects.toThrow();
        await expect(client.setSyncSchedule(7, 12)).rejects.toThrow();
        await expect(client.setSyncSchedule(7, 12)).rejects.toThrow();
        await expect(client.deleteSyncSchedule(7)).rejects.toThrow(/not found/);
    });
    it("binds a background key only to the initial request and rejects impossible window counts", async () => {
        const client = await freshClient();
        const runId = "a0000000-1234-4abc-8123-123456789abc";
        const windows = { total: 2, committed: 1, last: null };
        const result = {
            runId,
            stage: "running",
            sourceCount: 1,
            committedSources: 0,
            inserted: 1,
            skipped: 0,
            windows,
        };
        const period = { kind: "incremental" } as const;
        const answer = { code: "1234", challengeId: "otp" };
        fetch
            .mockResolvedValueOnce(ok(result))
            .mockResolvedValueOnce(ok(result))
            .mockResolvedValueOnce(ok({ ...result, windows: { ...windows, committed: 3 } }));
        expect(await client.backgroundSync(7, { period, key: runId, accountId: 18 })).toEqual(
            result,
        );
        expect(fetch).toHaveBeenLastCalledWith("/api/connections/7/sync?background=true", {
            method: "POST",
            headers: { "Content-Type": "application/json", "Idempotency-Key": runId },
            body: JSON.stringify({ period, accountId: 18 }),
        });
        await client.backgroundSync(7, answer);
        expect(fetch.mock.calls[1]![1].headers).not.toHaveProperty("Idempotency-Key");
        expect(fetch).toHaveBeenLastCalledWith("/api/connections/7/sms?background=true", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(answer),
        });
        await expect(client.syncProgress(7)).rejects.toThrow();
    });
    it("validates background snapshots and scopes resume and cancellation", async () => {
        const client = await freshClient();
        const runId = "a0000000-1234-4abc-8123-123456789abc";
        const progress = {
            runId,
            stage: "running",
            sourceCount: 1,
            committedSources: 0,
            inserted: 0,
            skipped: 0,
        };
        fetch
            .mockResolvedValueOnce(ok(progress))
            .mockResolvedValueOnce(ok(progress))
            .mockResolvedValueOnce(ok({ cancelled: 7 }))
            .mockResolvedValueOnce(ok({ ...progress, committedSources: 2 }));
        expect(await client.backgroundSync(7, { runId })).toEqual(progress);
        expect(fetch.mock.calls[0]![0]).toBe(
            `/api/connections/7/sync/${runId}/resume?background=true`,
        );
        expect(await client.syncProgress(7)).toEqual(progress);
        await client.cancelConnectionSync(7, runId);
        expect(fetch.mock.calls[2]![0]).toBe(`/api/connections/7/cancel?run_id=${runId}`);
        await expect(client.syncProgress(7)).rejects.toThrow();
    });
    it("binds foreground close only to valid run headers from the matching response", async () => {
        const client = await freshClient();
        const body = { status: "awaiting_sms", message: null, challenge: null };
        const first = crypto.randomUUID();
        const second = crypto.randomUUID();
        for (const id of [first, second, "invalid"]) {
            const response = ok(body);
            response.headers.set("X-Sync-Run-Id", id);
            fetch.mockResolvedValueOnce(response);
        }
        expect(await client.syncConnection(7)).toEqual({ ...body, cancelRunId: first });
        expect(await client.submitConnectionSms(7, "0000")).toEqual({
            ...body,
            cancelRunId: second,
        });
        expect(await client.syncConnection(7)).toEqual(body);
    });

    it("sends retry identity only for a finite window", async () => {
        const client = await freshClient();
        const key = "a0000000-1234-4abc-8123-123456789abc";
        await client.syncConnection(1, { kind: "preset", value: "last_7_days" }, key);
        await client.syncConnection(1);
        await client.submitConnectionSms(1, "0123", "second");
        expect(fetch.mock.calls[2]![1].body).toBe(
            JSON.stringify({ code: "0123", challengeId: "second" }),
        );
        expect(fetch.mock.calls[2]![1].headers["Idempotency-Key"]).toBeUndefined();
        expect(fetch.mock.calls[0]![1].headers["Idempotency-Key"]).toBe(key);
        expect(fetch.mock.calls[1]![1].headers["Idempotency-Key"]).toBeUndefined();
        await client.syncConnection(1, undefined, key);
        expect(fetch.mock.calls[3]![1].headers["X-Sync-Preview-Key"]).toBe(key);
        expect(fetch.mock.calls[3]![1].body).toBeUndefined();
    });

    it("returns the created transfer identifier after converting a transaction", async () => {
        fetch.mockResolvedValueOnce(ok({ transfer_id: "converted-42" }));
        expect(await api.convertToTransfer(42, 7)).toEqual({ transferId: "converted-42" });
        expect(fetch).toHaveBeenCalledOnce();
        const [url, options] = fetch.mock.calls[0]!;
        expect(url).toBe("/api/transfers/from-transaction/42");
        expect(options.method).toBe("POST");
        expect(JSON.parse(requireString(options.body))).toEqual({ accountId: 7 });
    });

    it("returns the persisted allocation and category when linking and unlinking a refund", async () => {
        fetch.mockResolvedValueOnce(
            ok({ ok: true, refundOfId: 9, refundPartId: "book", categoryId: 7 }),
        );
        await expect(api.linkRefund(4, 9, "book")).resolves.toMatchObject({
            refundOfId: 9,
            refundPartId: "book",
            categoryId: 7,
        });
        fetch.mockResolvedValueOnce(ok({ ok: true, categoryId: null }));
        await expect(api.unlinkRefund(4)).resolves.toMatchObject({ categoryId: null });
    });

    it("keeps reminder snapshots distinct from edited rows and leaves retries to the caller", async () => {
        const listed = await api.recurring();
        expect(listed.createdTransactionIds).toEqual([]);
        expect(listed.rows[0]?.amount).toBe(-150000);
        expect(listed.dueReminders[0]?.snapshot.amount).toBe(-120000);
        const processed = await api.processRecurring();
        expect(processed.createdTransactionIds).toEqual([9]);
        expect(processed.materializationTruncated).toBe(true);
        expect(fetch).toHaveBeenCalledTimes(2);
    });

    it.each([{ interval: 0 }, { amount: 1.5 }, { amount: 0 }, { endDate: "2025-12-31" }])(
        "rejects invalid schedule fields before writing: %j",
        async (invalid) => {
            const body = { ...recurringBody, ...invalid };
            await expect(api.createRecurring(body)).rejects.toThrow();
            await expect(api.updateRecurring(7, body)).rejects.toThrow();
            expect(fetch).not.toHaveBeenCalled();
        },
    );

    it("allows a schedule ending on its first day", async () => {
        const body = { ...recurringBody, endDate: recurringBody.startDate };
        await expect(api.createRecurring(body)).resolves.toEqual({ id: 7 });
    });

    it("rejects an invalid reminder date before issuing a delete", async () => {
        await expect(api.acknowledgeReminder(7, "2026-02-30")).rejects.toThrow();
        expect(fetch).not.toHaveBeenCalled();
    });

    it("rejects a pending reminder without a snapshot", async () => {
        fetch.mockResolvedValueOnce(
            ok({
                rows: [],
                createdTransactionIds: [],
                dueReminders: [{ recurringId: 7, dueDate: "2026-01-01" }],
                materializationTruncated: false,
            }),
        );
        await expect(api.recurring()).rejects.toThrow();
    });

    it.each(ENDPOINTS)(
        "calls %s with the right url, method and body",
        async (_label, call, url, method, body) => {
            localStorage.setItem("monori_token", "secret");
            await call();

            expect(fetch).toHaveBeenCalledTimes(1);
            const [actualUrl, options] = fetch.mock.calls[0]!;
            expect(actualUrl).toBe(url);
            expect(options.method).toBe(method);
            expect(options.headers["Authorization"]).toBe("Bearer secret");

            if (body === undefined) {
                expect(options.body).toBeUndefined();
            } else {
                expect(options.headers["Content-Type"]).toBe("application/json");
                expect(JSON.parse(requireString(options.body))).toEqual(body);
            }
        },
    );

    it.each(ENDPOINTS)("rejects an invalid %s response at runtime", async (_label, call) => {
        fetch.mockResolvedValueOnce(ok(null));
        await expect(call()).rejects.toThrow();
    });

    it.each([
        { date: "2026-02-29", amount: 1, accountId: 1 },
        { date: "2026-01-01", amount: 2 ** 53, accountId: 1 },
    ])("rejects an unsafe transaction before sending it", async (body) => {
        await expect(api.createTx(body)).rejects.toThrow();
        expect(fetch).not.toHaveBeenCalled();
    });

    it("returns the persisted cells from a budget year copy", async () => {
        const response = {
            copied: 1,
            budgets: [{ categoryId: 2, year: 2028, month: 1, amount: 50_000 }],
        };
        fetch.mockResolvedValueOnce(ok(response));

        await expect(api.copyBudgetYear(2027, 2028)).resolves.toEqual(response);
    });

    it.each([
        ["reconcileHistory", () => api.reconcileHistory(1)],
        ["authLogin", () => api.authLogin("a@b.c", "pw")],
        ["authMe", () => api.authMe("token")],
        ["workbookPreview", () => api.workbookPreview(new File(["x"], "book.xlsx"))],
        ["workbookCommit", () => api.workbookCommit(new File(["x"], "book.xlsx"), {}, "skip")],
    ] satisfies Array<[string, () => Promise<unknown>]>)(
        "rejects an invalid %s response at runtime",
        async (_label, call) => {
            fetch.mockResolvedValueOnce(ok(null));
            await expect(call()).rejects.toThrow();
        },
    );

    // the token grant is form-encoded and calls the email "username" — a JSON
    // body or a "email" field is rejected by the OAuth2 endpoint
    it("posts the login as an OAuth2 password grant", async () => {
        await api.authLogin("a@b.c", "hunter2");
        const [url, options] = fetch.mock.calls[0]!;
        expect(url).toBe("/api/auth/token");
        expect(options.method).toBe("POST");
        expect(options.headers["Content-Type"]).toBe("application/x-www-form-urlencoded");
        expect(options.body).toBeInstanceOf(URLSearchParams);
        if (!(options.body instanceof URLSearchParams))
            throw new Error("expected an URL-encoded request body");
        const form = options.body;
        expect(form.get("username")).toBe("a@b.c");
        expect(form.get("password")).toBe("hunter2");
        expect([...form.keys()].sort()).toEqual(["password", "username"]);
    });

    it("authenticates authMe with the token it is handed, not the stored one", async () => {
        localStorage.setItem("monori_token", "stored");
        await api.authMe("explicit");
        const [url, options] = fetch.mock.calls[0]!;
        expect(url).toBe("/api/auth/me");
        expect(options.headers["Authorization"]).toBe("Bearer explicit");
    });

    it("sends no Authorization header when there is no token", async () => {
        await api.snapshot();
        expect(fetch.mock.calls[0]![1].headers).toEqual({});
    });

    it("decodes a binary snapshot seed and publishes only complete native ledgers", async () => {
        const media = "application/vnd.monori.snapshot";
        const frame = (total: number, magic = "MFKS") => {
            const metadata = new TextEncoder().encode(
                JSON.stringify({
                    ...snapshotResponse,
                    transactions: undefined,
                    transactionsTotal: total,
                }),
            );
            const buffer = new Uint8Array(8 + metadata.length + 7);
            buffer.set(new TextEncoder().encode(magic));
            new DataView(buffer.buffer).setUint32(4, metadata.length, true);
            buffer.set(metadata, 8);
            buffer.set([77, 70, 75, 76, 1, 0, 0], 8 + metadata.length);
            return new Response(buffer, {
                headers: {
                    "Content-Type": media,
                    "X-Monori-Cursor": "v1",
                    "X-Monori-Ledger": "9007199254740993",
                },
            });
        };
        fetch
            .mockResolvedValueOnce(frame(0))
            .mockResolvedValueOnce(frame(1))
            .mockResolvedValueOnce(frame(0, "FAIL"));
        const snapshot = await api.snapshot({ light: true, limit: 100 });
        expect(snapshot).toEqual(snapshotResponse);
        expect(cursors.get(snapshot)).toBe("v1");
        expect(ledgers.has(snapshot.transactions)).toBe(true);
        expect(revisions.get(snapshot)).toBe("9007199254740993");
        expect(new Headers(fetch.mock.calls[0]?.[1]?.headers).get("Accept")).toBe(media);
        await expect(api.snapshot({ light: true })).rejects.toThrow(
            "Inconsistent transaction count",
        );
        await expect(api.snapshot({ light: true })).rejects.toThrow("Invalid snapshot");
    });

    it("keeps prefetched ledger rows in WASM until the legacy consumer asks for them", async () => {
        const packet = Uint8Array.from(
            atob(
                "TUZLTAFkAgQKMjAyNi0wMi0wMWQG0KfQsNC5AAAGbWFudWFsAAABCgIAAQIBA2FiYwADUlVCBDEyMzQBE2h0dHBzOi8vZXhhbXBsZS5vcmcAAAIKMjAyNi0wMi0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAAIAAAABBAAAAAEGAQNhYmMK9QEAAQEyZA==",
            ),
            (c) => c.charCodeAt(0),
        );
        const page = new LedgerPage(packet);
        expect(page.window(1, 1, 5n)).toMatchObject([{ id: 1, amount: -123, description: "Чай" }]);
        expect(page.window(0, 2, 6n)).toEqual([]);
        expect(page.window(0, 1, 5n)).toMatchObject([{ id: 2 }]);
        page.free();
        expect(() => new LedgerPage(packet.slice(0, -1))).toThrow();
        const window = vi.spyOn(LedgerPage.prototype, "window");
        const media = "application/vnd.monori.ledger";
        fetch.mockResolvedValueOnce(
            new Response(packet, { headers: { "Content-Type": media, "X-Monori-Ledger": "12" } }),
        );
        const result = await api.transactions();
        expect(fetch.mock.calls[0]![1].headers).toMatchObject({ Accept: media });
        expect(revisions.get(result)).toBe("12");
        expect(result.total).toBe(100);
        expect(result.rowCount).toBe(2);
        expect(window).not.toHaveBeenCalled();
        expect(result.rows).toMatchObject([
            {
                id: 2,
                refundOfId: 1,
                refundPartId: "abc",
                card: "1234",
                currency: "RUB",
                bankUrl: "https://example.org",
            },
            {
                id: 1,
                refundIds: [2],
                refundAmounts: { "2": 50 },
                splits: [{ uid: "abc", categoryId: 5, amount: -123 }],
            },
        ]);
        expect(result.rows[1]).not.toHaveProperty("refundPartId");
        expect(window).toHaveBeenCalledTimes(1);
        window.mockRestore();
    });

    it.each([
        [0, 1001],
        [5001, 2001],
        [0, 0],
    ])(
        "counts all account history from totals, not page lengths (%i visible, %i hidden)",
        async (visible, hidden) => {
            fetch
                .mockResolvedValueOnce(ok({ total: visible, rows: [] }))
                .mockResolvedValueOnce(ok({ total: hidden, rows: [] }));
            await expect(api.accountTransactionCount(42)).resolves.toBe(visible + hidden);
            expect(fetch.mock.calls.map(([url]) => url)).toEqual([
                "/api/transactions?accountId=42&hidden=false&limit=1",
                "/api/transactions?accountId=42&hidden=true&limit=1",
            ]);
        },
    );

    it.each([0, 1])("rejects an account count if history request %i fails", async (failed) => {
        fetch.mockImplementation(async (url) => {
            if (url.includes(`hidden=${failed === 1}`)) throw new Error("offline");
            return ok({ total: 0, rows: [] });
        });
        await expect(api.accountTransactionCount(42)).rejects.toThrow("offline");
    });

    it("uses defaults, handles multipart payloads and downloads exports", async () => {
        await api.snapshot();
        expect(fetch.mock.calls[0]![0]).toBe("/api/snapshot");
        await api.transactions();
        expect(fetch.mock.calls[1]![0]).toBe("/api/transactions?limit=1000&offset=0");
        await api.deleteAccount(1);
        expect(fetch.mock.calls[2]![0]).toBe("/api/accounts/1");

        await api.workbookPreview(new File(["x"], "book.xlsx"));
        const [previewUrl, previewOpts] = fetch.mock.calls[3]!;
        expect(previewUrl).toBe("/api/import/workbook/preview");
        expect(previewOpts.body).toBeInstanceOf(FormData);
        const previewForm = requireFormData(previewOpts.body);
        expect(previewForm.get("file")).toBeInstanceOf(File);
        expect(requireFile(previewForm.get("file")).name).toBe("book.xlsx");

        await api.workbookCommit(new File(["x"], "book.xlsx"), { card: 1 }, "skip");
        const [commitUrl, commitOpts] = fetch.mock.calls[4]!;
        expect(commitUrl).toBe("/api/import/workbook/commit");
        const commitForm = requireFormData(commitOpts.body);
        expect(commitForm.get("mapping")).toBe('{"card":1}');
        expect(commitForm.get("budgetPolicy")).toBe("skip");

        const blob = await api.exportXlsx();
        expect(blob).toBeInstanceOf(Blob);
        expect(fetch.mock.calls[5]![0]).toBe("/api/export/xlsx");
    });

    it("round-trips an import prediction, comment and manual clear", async () => {
        const row = {
            date: "2026-03-01",
            amount: -123,
            currency: "RUB",
            description: "Cafe",
            bank_category: "Dining",
            mcc: "",
            card: "*1234",
            accountId: 1,
            categoryId: 2,
            predictedCategoryId: 2,
            comment: "Breakfast",
            duplicate: false,
            hash: "hash",
        };
        fetch.mockResolvedValueOnce(ok({ rows: [row], errors: [] }));
        const preview = await api.importPreview("statement");
        expect(preview.rows[0]).toMatchObject({
            bankCategory: "Dining",
            predictedCategoryId: 2,
            comment: "Breakfast",
        });
        const manual = { ...preview.rows[0]!, categoryId: null, categoryManual: true, comment: "" };
        await api.importCommit([manual]);
        expect(JSON.parse(requireString(fetch.mock.calls[1]![1].body))).toEqual({
            rows: [manual],
            accountId: null,
        });
    });

    it("routes an import to a chosen account instead of the null default", async () => {
        await api.importCommit([{ id: 3 }], 8);
        const [url, options] = fetch.mock.calls[0]!;
        expect(url).toBe("/api/import/commit");
        expect(JSON.parse(requireString(options.body))).toEqual({
            rows: [{ id: 3 }],
            accountId: 8,
        });
    });

    it("sends explicit false admin SQL safeguards by default", async () => {
        await api.adminSql("select 1");
        const [, options] = fetch.mock.calls[0]!;
        expect(JSON.parse(requireString(options.body))).toEqual({
            sql: "select 1",
            confirmWrite: false,
            dryRun: false,
        });
    });

    it("reports an export failure by status instead of returning a blob", async () => {
        fetch.mockResolvedValueOnce({ ok: false, status: 500, statusText: "Server Error" });
        await expect(api.exportXlsx()).rejects.toThrow("500 Server Error");
    });

    it("prefers the server's detail message over the bare status", async () => {
        fetch.mockResolvedValueOnce({
            ok: false,
            status: 400,
            statusText: "Bad",
            url: "/api/x",
            json: vi.fn().mockResolvedValue({ detail: "Bad input" }),
        });
        await expect(api.snapshot()).rejects.toThrow("Bad input");
    });

    it("uses the status when JSON has no detail", async () => {
        fetch.mockResolvedValueOnce({
            ok: false,
            status: 500,
            statusText: "Internal Server Error",
            url: "/api/x",
            json: vi.fn().mockResolvedValue({ message: "hidden" }),
        });
        await expect(api.snapshot()).rejects.toThrow("500 Internal Server Error");
    });

    it("falls back to the status when the error body is unreadable", async () => {
        fetch.mockResolvedValueOnce({
            ok: false,
            status: 500,
            statusText: "Server Error",
            url: "/api/x",
            json: vi.fn().mockRejectedValue(new Error("not json")),
        });
        await expect(api.snapshot()).rejects.toThrow("500 Server Error");
    });

    it("publishes, reads and updates inbox entries", async () => {
        localStorage.setItem("monori_token", "replacement");
        const draft = { id: "a/b", title: "Release", message: "New features" };
        const item = { ...draft, time: 123, read: false };
        fetch
            .mockResolvedValueOnce(ok({ recipients: 3 }))
            .mockResolvedValueOnce(ok([item]))
            .mockResolvedValueOnce(ok({ ok: true }))
            .mockResolvedValueOnce(ok({ ok: true }));
        expect(await api.publishAnnouncement(draft, "original")).toEqual({ recipients: 3 });
        expect(await api.announcements(readToken())).toEqual([item]);
        expect(await api.markAnnouncements([item.id], true, "original")).toEqual({ ok: true });
        expect(await api.dismissAnnouncement(item.id, "original")).toEqual({ ok: true });
        expect(fetch.mock.calls.map(([, opts]) => opts.headers)).toMatchObject(
            ["original", "replacement", "original", "original"].map((value) => ({
                Authorization: `Bearer ${value}`,
            })),
        );
        expect(fetch.mock.calls.map(([url, opts]) => [url, opts.method, opts.body])).toEqual([
            ["/api/admin/announcements", "POST", JSON.stringify(draft)],
            ["/api/announcements", undefined, undefined],
            ["/api/announcements", "PATCH", JSON.stringify({ ids: [item.id], read: true })],
            ["/api/announcements/a%2Fb", "DELETE", undefined],
        ]);
    });

    it("tolerates blocked storage when reading the inbox", async () => {
        vi.stubGlobal("localStorage", {
            getItem: () => {
                throw new Error("Blocked");
            },
        });
        fetch.mockResolvedValueOnce(ok([]));
        expect(readToken()).toBeNull();
        expect(await api.announcements(readToken())).toEqual([]);
    });

    describe("an expired session", () => {
        let replace: ReturnType<typeof vi.fn>;
        beforeEach(() => {
            replace = vi.fn();
            vi.stubGlobal("location", { replace });
        });

        const unauthorized = (url: string) => ({
            ok: false,
            status: 401,
            statusText: "Unauthorized",
            url,
            json: vi.fn().mockRejectedValue(new Error()),
        });

        it("does not log out a replacement session after an old inbox request", async () => {
            localStorage.setItem("monori_token", "old");
            fetch.mockResolvedValueOnce(unauthorized("/api/announcements"));
            const pending = api.announcements(readToken());
            localStorage.setItem("monori_token", "new");
            await expect(pending).rejects.toThrow("401 Unauthorized");
            expect(localStorage.getItem("monori_token")).toBe("new");
            expect(replace).not.toHaveBeenCalled();
        });

        it("does not redirect for an empty token", async () => {
            localStorage.setItem("monori_token", "");
            fetch.mockResolvedValueOnce(unauthorized("/api/announcements"));
            await expect(api.announcements("")).rejects.toThrow("401 Unauthorized");
            expect(replace).not.toHaveBeenCalled();
        });

        it("reloads an expired demo without dropping the personal token", async () => {
            const reload = vi.fn();
            vi.stubGlobal("location", { pathname: "/demo/budget", reload, replace });
            localStorage.setItem("monori_token", "personal");
            fetch.mockResolvedValueOnce(
                Response.json({ token: "demo.expired", asOf: "2026-06-15", writable: true }),
            );
            await openDemoSession();
            fetch.mockResolvedValueOnce(unauthorized("/api/snapshot"));
            await expect(api.snapshot()).rejects.toThrow("401 Unauthorized");
            expect(reload).toHaveBeenCalledOnce();
            expect(replace).not.toHaveBeenCalled();
            expect(localStorage.getItem("monori_token")).toBe("personal");
        });

        it("drops the token and sends the user to the login page", async () => {
            localStorage.setItem("monori_token", "secret");
            fetch.mockResolvedValueOnce(unauthorized("/api/snapshot"));
            await expect(api.snapshot()).rejects.toThrow("401 Unauthorized");
            expect(localStorage.getItem("monori_token")).toBeNull();
            expect(replace).toHaveBeenCalledWith("/login");
        });

        // a rejected login is just a wrong password: bouncing the user off the
        // login page they are already on would lose what they typed
        it("leaves the session alone when the auth endpoint itself says 401", async () => {
            localStorage.setItem("monori_token", "secret");
            fetch.mockResolvedValueOnce(unauthorized("/api/auth/token"));
            await expect(api.authLogin("a@b.c", "wrong")).rejects.toThrow("401 Unauthorized");
            expect(localStorage.getItem("monori_token")).toBe("secret");
            expect(replace).not.toHaveBeenCalled();
        });

        it("leaves the session alone when authMe says 401", async () => {
            localStorage.setItem("monori_token", "secret");
            fetch.mockResolvedValueOnce(unauthorized("/api/auth/me"));
            await expect(api.authMe("secret")).rejects.toThrow("401 Unauthorized");
            expect(localStorage.getItem("monori_token")).toBe("secret");
            expect(replace).not.toHaveBeenCalled();
        });

        // nothing to expire when the user was never signed in
        it("does not redirect an anonymous caller", async () => {
            fetch.mockResolvedValueOnce(unauthorized("/api/snapshot"));
            await expect(api.snapshot()).rejects.toThrow("401 Unauthorized");
            expect(replace).not.toHaveBeenCalled();
        });

        it("leaves the session alone for a non-401 failure", async () => {
            localStorage.setItem("monori_token", "secret");
            fetch.mockResolvedValueOnce({
                ok: false,
                status: 403,
                statusText: "Forbidden",
                url: "/api/snapshot",
                json: vi.fn().mockRejectedValue(new Error()),
            });
            await expect(api.snapshot()).rejects.toThrow("403 Forbidden");
            expect(localStorage.getItem("monori_token")).toBe("secret");
            expect(replace).not.toHaveBeenCalled();
        });
    });
});
