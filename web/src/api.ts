import { ensureKernelReady } from "./engine/kernel.js";
import { retainPage } from "./engine/reportWorker.js";
import { reconstruct } from "./ledgerDelta.js";
import { packets, registerSeed, ledgerRows, revisions } from "./engine/ledger.js";
import { pageCache, forgetLedger } from "./ledgerCache.js";
import { LedgerPage } from "../mfk/mfk_wasm.js";
import { beginLoad, durations, traceRead } from "./loadTrace.js";
import { readBudgetTable } from "./engine/budget.js";
import { cursors, sendWrite } from "./live.js";
import type {
    AccountCreate,
    AccountPatch,
    ReconcileEvent,
    BudgetCell,
    CategoryCreate,
    CategoryPatch,
    Id,
    ImportPreview,
    ImportResult,
    ImportRow,
    Snapshot,
    ManualSyncPeriod,
    SyncResult,
    SyncCommand,
    SyncProgress,
    Transaction,
    TransactionCreate,
    TransactionPage,
    TransactionPatch,
    TransactionSplit,
    TransferCreate,
    TransferReview,
    TransferPair,
    TransferSuggestion,
    User,
    AvailableConnector,
    WorkbookPreview,
    WorkbookResult,
    AdminActivity,
    AdminOverview,
    AdminSqlResult,
    AdminTransaction,
    AdminUserDetail,
    AdminUserSummary,
} from "./types.js";
import { z } from "zod";
import {
    adminActivitySchema,
    adminOverviewSchema,
    adminSqlResultSchema,
    adminTransactionSchema,
    adminUserDetailSchema,
    adminUserSummarySchema,
    authTokenSchema,
    availableConnectorsSchema,
    budgetCellSchema,
    cancelledResponseSchema,
    connectionSchema,
    dashboardLayoutSchema,
    deletedCountResponseSchema,
    deletedResponseSchema,
    deltaResponseSchema,
    duplicatesResponseSchema,
    entitySchema,
    importPreviewSchema,
    importResultSchema,
    okResponseSchema,
    refundLinkResponseSchema,
    refundSuggestionsResponseSchema,
    refundUnlinkResponseSchema,
    setResponseSchema,
    snapshotSchema,
    splitsResponseSchema,
    syncResultSchema,
    syncProgressSchema,
    syncScheduleSchema,
    syncPreviewSchema,
    transactionPageSchema,
    transactionCreateSchema,
    transferDetectionResponseSchema,
    transferIdResponseSchema,
    transferSuggestionsResponseSchema,
    userSchema,
    workbookPreviewSchema,
    workbookResultSchema,
} from "./apiSchemas.js";

export function readToken() {
    try {
        return localStorage.getItem("monori_token");
    } catch {
        return null;
    }
}

const tokenHeader = (token: string | null): Record<string, string> => {
    return token == null || token === "" ? {} : { Authorization: `Bearer ${token}` };
};

const apiFetch = (url: string, opts: RequestInit = {}, session = readToken()) => {
    const headers = tokenHeader(session);
    if (opts.headers instanceof Headers) {
        for (const [name, value] of opts.headers.entries()) headers[name] = value;
    } else if (Array.isArray(opts.headers)) {
        for (const [name, value] of opts.headers) headers[name] = value;
    } else if (opts.headers != null) {
        Object.assign(headers, opts.headers);
    }
    if (opts.method != null && opts.method !== "GET") return sendWrite(url, opts, headers);
    traceRead(url, headers);
    return fetch(url, { ...opts, headers });
};

export class ApiConflict extends Error {}

const json =
    <Schema extends z.ZodType>(schema: Schema, session = readToken()) =>
    async (response: Response): Promise<z.output<Schema>> => {
        if (!response.ok) {
            if (
                response.status === 401 &&
                !response.url.includes("/api/auth/") &&
                session != null &&
                session !== "" &&
                session === readToken()
            ) {
                forgetLedger();
                localStorage.removeItem("monori_token");
                window.location.replace("/login");
            }
            let detail = `${response.status} ${response.statusText}`;
            try {
                const body: unknown = await response.json();
                const missing = z
                    .object({
                        detail: z.object({
                            reason: z.literal("missing_baseline"),
                            accountIds: z.array(z.number().int()),
                        }),
                    })
                    .safeParse(body);
                if (missing.success)
                    detail = `No verified baseline for ${missing.data.detail.accountIds.map((id) => `#${id}`).join(", ")}. Choose a period ending today first. Only complete or confirmed empty results count.`;
                if (
                    typeof body === "object" &&
                    body !== null &&
                    "detail" in body &&
                    typeof body.detail === "string"
                ) {
                    detail = body.detail;
                }
            } catch {
                detail = `${response.status} ${response.statusText}`;
            }
            if (response.status === 409) throw new ApiConflict(detail);
            throw new Error(detail, { cause: response.status });
        }
        return schema.parse(await response.json());
    };

const snapshotMedia = "application/vnd.monori.snapshot";
const metadataSchema = snapshotSchema.omit({ transactions: true });
async function readSnapshot(response: Response): Promise<Snapshot> {
    if (!response.ok || response.headers.get("Content-Type") !== snapshotMedia)
        return json(snapshotSchema)(response);
    const buffer = await response.arrayBuffer();
    const frame = new DataView(buffer);
    if (frame.getUint32(0) !== 0x4d464b53) throw new Error("Invalid snapshot");
    const size = frame.getUint32(4, true);
    const metadata = metadataSchema.parse(
        JSON.parse(
            new TextDecoder("utf-8", { fatal: true }).decode(new Uint8Array(buffer, 8, size)),
        ),
    );
    await ensureKernelReady();
    const page = new LedgerPage(new Uint8Array(buffer, 8 + size));
    if (metadata.transactionsTotal !== page.total() || page.count() > page.total())
        throw new Error("Inconsistent transaction count");
    const transactions = ledgerRows.parse(page.window(0, page.count())).reverse();
    retainPage(page, new Uint8Array(buffer, 8 + size));
    registerSeed(transactions, page);
    const seed = { ...metadata, transactions };
    const revision = response.headers.get("X-Monori-Ledger");
    if (revision !== null) revisions.set(seed, revision);
    return seed;
}

const ledgerMedia = "application/vnd.monori.ledger";
async function readLedgerPage(
    url: string,
    retry = false,
    snapshot?: Snapshot,
    next?: string,
): Promise<TransactionPage> {
    const token = readToken();
    const expected = snapshot && revisions.get(snapshot);
    const cache = retry ? undefined : await pageCache(url, token, expected, snapshot, next);
    if (cache?.verified !== undefined) return decodePage(cache.data, cache.verified);
    const headers: Record<string, string> = { Accept: ledgerMedia };
    if (cache?.etag != null) headers["If-None-Match"] = cache.etag;
    if (cache?.data && typeof Worker !== "undefined") headers["X-Monori-Delta"] = "1";
    const response = await apiFetch(url, { headers }, token);
    const cached = response.status === 304 ? cache?.data : undefined;
    let bytes: ArrayBuffer;
    if (
        response.ok &&
        response.headers.get("Content-Type") === "application/vnd.monori.delta" &&
        cache?.data
    ) {
        try {
            bytes = await reconstruct({
                base: cache.data,
                delta: await response.arrayBuffer(),
                target: response.headers.get("X-Monori-Target"),
            });
        } catch (error) {
            if (readToken() !== token) throw error;
            return readLedgerPage(url, true);
        }
    } else {
        if (!cached && (!response.ok || response.headers.get("Content-Type") !== ledgerMedia))
            return json(transactionPageSchema, token)(response);
        bytes = cached ?? (await response.arrayBuffer());
    }
    const revision = response.headers.get("X-Monori-Ledger");
    const page = await decodePage(bytes, revision);
    if (
        cache &&
        (!cached ||
            (expected !== undefined &&
                revision === expected &&
                localStorage.getItem("monori_ledger_storage") === "sqlite"))
    )
        void cache.save(bytes, revision).catch(() => undefined);
    return page;
}

async function decodePage(bytes: ArrayBuffer, revision: string | null): Promise<TransactionPage> {
    await ensureKernelReady();
    const page = new LedgerPage(new Uint8Array(bytes));
    const rowCount = page.count();
    let rows: Transaction[] | undefined;
    const result: TransactionPage = {
        total: page.total(),
        rowCount,
        get rows() {
            if (!rows) {
                rows = ledgerRows.parse(page.window(0, rowCount));
            }
            return rows;
        },
    };
    retainPage(page, new Uint8Array(bytes));
    if (revision !== null) revisions.set(result, revision);
    packets.set(result, page);
    return result;
}

async function foregroundResult(response: Response): Promise<SyncResult> {
    const result = await json(syncResultSchema)(response);
    const run = z.uuid().safeParse(response.headers.get("X-Sync-Run-Id"));
    return run.success ? { ...result, cancelRunId: run.data } : result;
}

interface OkResponse {
    ok?: boolean;
    set?: number;
}

interface IdResponse {
    id: Id;
}

interface TransferResponse {
    transferId: string;
}

interface SplitResponse {
    splits: TransactionSplit[];
}

async function copyBudgetYear(
    fromYear: number,
    toYear: number,
): Promise<{ copied: number; budgets: BudgetCell[] }> {
    return apiFetch("/api/budgets/copy", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fromYear, toYear }),
    }).then(json(z.object({ copied: z.number(), budgets: z.array(budgetCellSchema) })));
}

function deleteTransferWithLegs(transferId: string): Promise<{ deleted: number }> {
    return apiFetch(`/api/transfers/${transferId}/with-legs`, { method: "DELETE" }).then(
        json(deletedCountResponseSchema),
    );
}

const viewSchema = snapshotSchema.omit({ transactions: true, transfers: true }).extend({
    start: z.number().int(),
    first: z.number().int(),
    last: z.number().int(),
    counts: z.record(z.string(), z.number().int().positive()),
    year: z.number().int().optional(),
});
async function readView(response: Response, floor: number, year: number): Promise<Snapshot> {
    if (!response.ok) return json(z.never())(response);
    const buffer = await response.arrayBuffer();
    const frame = new DataView(buffer);
    const version = frame.getUint32(0);
    if (version !== 0x4d425631 && version !== 0x4d425632) throw new Error("Invalid budget view");
    const bootstrap = version === 0x4d425632;
    const header = bootstrap ? 16 : 8;
    const size = frame.getUint32(4, true);
    const tableSize = bootstrap ? frame.getUint32(8, true) : 0;
    const packetSize = bootstrap ? frame.getUint32(12, true) : buffer.byteLength - header - size;
    if (
        packetSize === 0 ||
        tableSize % 8 !== 0 ||
        header + size + tableSize + packetSize !== buffer.byteLength
    )
        throw new Error("Invalid budget view");
    const text = new TextDecoder("utf-8", { fatal: true }).decode(
        new Uint8Array(buffer, header, size),
    );
    const data: unknown = JSON.parse(text);
    const { start, first, last, counts, year: tableYear, ...metadata } = viewSchema.parse(data);
    let initial;
    if (bootstrap) {
        if (tableYear !== year || start > year) throw new Error("Invalid budget view year");
        const table = new BigInt64Array(tableSize / 8);
        for (let i = 0; i < table.length; i++)
            table[i] = frame.getBigInt64(header + size + i * 8, true);
        initial = { year, results: readBudgetTable(table, Math.max(start, year - 1), year) };
    }
    const original: Snapshot = { ...metadata, transactions: [], transfers: [] };
    const packet = new Uint8Array(buffer, header + size + tableSize, packetSize);
    const snapshot: Snapshot = {
        ...original,
        budgetView: {
            original,
            start,
            first,
            last,
            counts,
            packet,
            floor,
            ...(initial && { initial }),
        },
    };
    const cursor = response.headers.get("X-Monori-Cursor");
    if (cursor != null) cursors.set(snapshot, cursor);
    return snapshot;
}

export function rulesRequest<S extends z.ZodType>(
    path: string,
    schema: S,
    body?: unknown,
    method = "POST",
) {
    return apiFetch(
        "/api/rules" + path,
        body === undefined
            ? {}
            : {
                  method,
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify(body),
              },
    ).then(json(schema));
}
export class DashboardAccountChanged extends Error {}

const layoutUrl = (owner: string) => `/api/dashboard/layout?owner_id=${encodeURIComponent(owner)}`;

export const api = {
    dashboardLayout: (owner: string, signal: AbortSignal) =>
        apiFetch(layoutUrl(owner), { signal }).then(json(dashboardLayoutSchema)),
    saveDashboardLayout: async (owner: string, layout: z.infer<typeof dashboardLayoutSchema>) => {
        const response = await apiFetch(layoutUrl(owner), {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(layout),
        });
        if (response.status === 403) throw new DashboardAccountChanged();
        return response.status === 409 ? null : json(dashboardLayoutSchema)(response);
    },
    async budgetBasis(floor: string) {
        const response = await apiFetch(`/api/budgets/basis?floor=${encodeURIComponent(floor)}`);
        if (!response.ok) return json(z.never())(response);
        return new Uint8Array(await response.arrayBuffer());
    },
    receiptChoices(id: Id) {
        return apiFetch(`/api/fns-receipts/${id}`).then(
            json(
                z.array(
                    z.object({
                        linked: z.number().nullable(),
                        transaction_uid: z.string().min(1),
                        manual: z.boolean(),
                        receipt: z.object({
                            key: z.string(),
                            issued: z.string(),
                            operation: z.number(),
                            total: z.number(),
                            amount: z.number(),
                            seller: z.string(),
                            inn: z.string(),
                            place: z.string(),
                        }),
                    }),
                ),
            ),
        );
    },
    decideReceipt(
        id: Id,
        previous: string | null,
        key: string,
        link: boolean,
        transactionUid: string,
    ) {
        return apiFetch(`/api/fns-receipts/${id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ previous, key, link, transaction_uid: transactionUid }),
        }).then(json(z.boolean()));
    },
    createTransactionLink: (ids: Id[]) =>
        apiFetch("/api/transaction-links", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids }),
        }).then(json(z.object({ link: z.string() }))),
    resolveTransactionLink: (link: string) =>
        apiFetch(`/api/transaction-links/${encodeURIComponent(link)}`).then(
            json(z.object({ ids: z.array(z.number().int()), size: z.number().int() })),
        ),
    rotateMcpToken: () =>
        apiFetch("/api/mcp-token", { method: "POST" }).then(json(z.object({ token: z.string() }))),
    revokeMcpToken: async () => {
        const response = await apiFetch("/api/mcp-token", { method: "DELETE" });
        if (!response.ok) throw new Error("Could not revoke MCP access");
    },
    rulesContext: (): Promise<Pick<Snapshot, "accounts" | "groups" | "categories">> =>
        rulesRequest(
            "/context",
            snapshotSchema.pick({ accounts: true, groups: true, categories: true }),
        ),
    snapshot: async ({
        light = false,
        limit,
        budgetFloor,
    }: {
        light?: boolean;
        limit?: number;
        budgetFloor?: number | undefined;
    } = {}): Promise<Snapshot> => {
        if (budgetFloor != null) {
            const started = performance.now();
            const year = new Date().getFullYear();
            const response = await apiFetch(`/api/budgets/view?floor=${budgetFloor}&year=${year}`);
            if (response.status !== 404 && response.status !== 422) {
                const view = await readView(response, budgetFloor, year);
                durations.fetch = performance.now() - started;
                return view;
            }
        }
        const qs = new URLSearchParams();
        if (light) qs.set("light", "1");
        if (limit != null) qs.set("limit", String(limit));
        const q = qs.toString();
        return apiFetch(
            `/api/snapshot${q === "" ? "" : `?${q}`}`,
            light ? { headers: { Accept: snapshotMedia } } : {},
        ).then(async (response) => {
            const snapshot = await readSnapshot(response);
            const cursor = response.headers.get("X-Monori-Cursor");
            if (cursor != null) cursors.set(snapshot, cursor);
            return snapshot;
        });
    },
    transactions: ({
        limit = 1000,
        offset = 0,
        snapshot,
    }: { limit?: number; offset?: number; snapshot?: Snapshot } = {}): Promise<TransactionPage> =>
        readLedgerPage(
            `/api/transactions?limit=${limit}&offset=${offset}`,
            false,
            snapshot,
            offset + limit < (snapshot?.transactionsTotal ?? 0)
                ? `/api/transactions?limit=${limit}&offset=${offset + limit}`
                : undefined,
        ),
    putBudget: (cell: BudgetCell & { expectedAmount?: number }): Promise<OkResponse> =>
        apiFetch("/api/budgets", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(cell),
        }).then(json(okResponseSchema)),
    copyBudgetYear,
    bulkBudgets: (cells: Array<BudgetCell & { expectedAmount?: number }>): Promise<OkResponse> =>
        apiFetch("/api/budgets/bulk", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ cells }),
        }).then(json(setResponseSchema)),
    accountTransactionCount: async (accountId: Id): Promise<number> => {
        const pages = await Promise.all(
            [false, true].map((hidden) =>
                apiFetch(`/api/transactions?accountId=${accountId}&hidden=${hidden}&limit=1`).then(
                    json(transactionPageSchema),
                ),
            ),
        );
        return pages.reduce((total, page) => total + page.total, 0);
    },
    hiddenTx: (offset = 0): Promise<TransactionPage> =>
        apiFetch(`/api/transactions?hidden=true&limit=1000&offset=${offset}`).then(
            json(transactionPageSchema),
        ),
    createTx: async (body: TransactionCreate): Promise<IdResponse> => {
        const checked = transactionCreateSchema.parse(body);
        return apiFetch("/api/transactions", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(checked),
        }).then(json(entitySchema));
    },
    patchTx: (id: Id, patch: TransactionPatch): Promise<OkResponse> =>
        apiFetch(`/api/transactions/${id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
        }).then(json(okResponseSchema)),
    replaceTxSplits: (id: Id, parts: Array<Omit<TransactionSplit, "id">>): Promise<SplitResponse> =>
        apiFetch(`/api/transactions/${id}/splits`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ parts }),
        }).then(json(splitsResponseSchema)),
    refundSuggestions: (
        id: Id,
        includeAll = false,
        sourceUid?: string,
    ): Promise<{ rows: Transaction[] }> => {
        const params = new URLSearchParams();
        if (includeAll) params.set("include_all", "true");
        if (sourceUid !== undefined) params.set("source_uid", sourceUid);
        const query = params.size ? `?${params.toString()}` : "";
        return apiFetch(`/api/transactions/${id}/refund-suggestions${query}`).then(
            json(refundSuggestionsResponseSchema),
        );
    },
    linkRefund: (
        id: Id,
        originalId: Id,
        partUid?: string,
        source?: TransactionSplit,
    ): Promise<{
        refundOfId: Id;
        refundPartId?: string | null | undefined;
        categoryId: Id | null;
    }> =>
        apiFetch(`/api/transactions/${id}/refund`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                originalId,
                partUid,
                sourceUid: source?.uid,
                sourceAmount: source?.amount,
            }),
        }).then(json(refundLinkResponseSchema)),
    unlinkRefund: (id: Id): Promise<{ categoryId: Id | null }> =>
        apiFetch(`/api/transactions/${id}/refund`, { method: "DELETE" }).then(
            json(refundUnlinkResponseSchema),
        ),
    bulkTransactions: (
        action: "hide" | "unhide" | "delete",
        ids: Id[],
        expected: (string | null)[],
    ) =>
        apiFetch("/api/transactions/bulk", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action, ids, expected }),
        }).then(json(z.object({ affected: z.number().int() }))),
    deleteTx: (id: Id): Promise<OkResponse> =>
        apiFetch(`/api/transactions/${id}`, { method: "DELETE" }).then(json(okResponseSchema)),
    createAccount: (body: AccountCreate): Promise<IdResponse> =>
        apiFetch("/api/accounts", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(json(entitySchema)),
    patchAccount: (id: Id, patch: AccountPatch): Promise<OkResponse> =>
        apiFetch(`/api/accounts/${id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
        }).then(json(okResponseSchema)),
    deleteAccount: (id: Id, reassignTo?: Id | null): Promise<OkResponse> =>
        apiFetch(`/api/accounts/${id}${reassignTo == null ? "" : `?reassignTo=${reassignTo}`}`, {
            method: "DELETE",
        }).then(json(okResponseSchema)),
    reorderAccounts: (ids: Id[]): Promise<void> =>
        apiFetch("/api/accounts/reorder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids }),
        })
            .then(json(okResponseSchema))
            .then(() => undefined),
    reconcileHistory(id: Id): Promise<ReconcileEvent[]> {
        return apiFetch(`/api/accounts/${id}/reconciles`).then(
            json(
                z.array(
                    z.object({
                        id: z.number().int(),
                        createdAt: z.string(),
                        actualBalance: z.number().int(),
                        computedBalance: z.number().int(),
                        delta: z.number().int(),
                        adjustmentTxId: z.number().int().nullable(),
                    }),
                ),
            ),
        );
    },
    reconcileAccount: (id: Id, actualBalance: number): Promise<{ delta: number }> =>
        apiFetch(`/api/accounts/${id}/reconcile`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ actualBalance }),
        }).then(json(deltaResponseSchema)),
    convertToTransfer(id: Id, accountId: Id, categoryId?: Id): Promise<TransferResponse> {
        return apiFetch(`/api/transfers/from-transaction/${id}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ accountId, categoryId }),
        }).then(json(transferIdResponseSchema));
    },
    createTransfer: (body: TransferCreate): Promise<TransferResponse> =>
        apiFetch("/api/transfers", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(json(transferIdResponseSchema)),
    // DELETE splits the transfer back into two ordinary transactions; the rows
    // are never removed, since half of them came from a bank
    splitTransfer: (transferId: string): Promise<OkResponse> =>
        apiFetch(`/api/transfers/${transferId}`, { method: "DELETE" }).then(json(okResponseSchema)),
    deleteTransferWithLegs,
    linkTransfer: (body: TransferPair & Partial<TransferReview>): Promise<TransferResponse> =>
        apiFetch("/api/transfers/link", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(json(transferIdResponseSchema)),
    transferSuggestions: (): Promise<{ rows: TransferSuggestion[]; transactions: Transaction[] }> =>
        apiFetch("/api/transfers/suggestions?reviewAccounts=true").then(
            json(transferSuggestionsResponseSchema),
        ),
    dismissTransferSuggestion: (body: TransferPair): Promise<OkResponse> =>
        apiFetch("/api/transfers/suggestions/dismiss", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(json(okResponseSchema)),
    detectTransfers: (): Promise<{ merged: string[]; suggested: number }> =>
        apiFetch("/api/transfers/detect", { method: "POST" }).then(
            json(transferDetectionResponseSchema),
        ),
    createCategory: (body: CategoryCreate): Promise<IdResponse> =>
        apiFetch("/api/categories", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(json(entitySchema)),
    keywordHistory: (
        id: Id,
        body: { token?: string; overwrite?: boolean; includeConflicts?: boolean } = {},
    ) =>
        apiFetch(`/api/categories/${id}/keyword-history`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(
            json(
                z.object({
                    token: z.string(),
                    uncategorized: z.number(),
                    other: z.number(),
                    current: z.number(),
                    conflicts: z.array(
                        z.object({
                            id: z.number(),
                            description: z.string(),
                            categories: z.array(z.string()),
                            categoryId: z.number().nullable(),
                        }),
                    ),
                }),
            ),
        ),
    patchCategory: (id: Id, patch: CategoryPatch): Promise<OkResponse> =>
        apiFetch(`/api/categories/${id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
        }).then(json(okResponseSchema)),
    archiveGoal: (id: Id): Promise<OkResponse> =>
        apiFetch(`/api/categories/${id}/archive-goal`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
        }).then(json(okResponseSchema)),
    deleteCategory: (id: Id): Promise<OkResponse> =>
        apiFetch(`/api/categories/${id}`, { method: "DELETE" }).then(json(okResponseSchema)),
    mergeCategory: (id: Id, into: Id): Promise<OkResponse> =>
        apiFetch(`/api/categories/${id}/merge`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ into }),
        }).then(json(okResponseSchema)),
    reorderCategories: (ids: Id[]): Promise<OkResponse> =>
        apiFetch("/api/categories/reorder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids }),
        }).then(json(okResponseSchema)),
    createGroup: (body: { name: string; kind: string }): Promise<IdResponse> =>
        apiFetch("/api/groups", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(json(entitySchema)),
    patchGroup: (id: Id, patch: { name?: string; kind?: string }): Promise<OkResponse> =>
        apiFetch(`/api/groups/${id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
        }).then(json(okResponseSchema)),
    deleteGroup: (id: Id): Promise<OkResponse> =>
        apiFetch(`/api/groups/${id}`, { method: "DELETE" }).then(json(okResponseSchema)),
    reorderGroups: (ids: Id[]): Promise<OkResponse> =>
        apiFetch("/api/groups/reorder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids }),
        }).then(json(okResponseSchema)),
    importPreview: (text: string, accountId: Id | null = null): Promise<ImportPreview> =>
        apiFetch("/api/import/preview", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, accountId }),
        }).then(json(importPreviewSchema)),
    importDuplicates: (
        rows: Array<Pick<ImportRow, "date" | "amount"> & Partial<ImportRow>>,
    ): Promise<{ duplicates: boolean[] }> =>
        apiFetch("/api/import/duplicates", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rows }),
        }).then(json(duplicatesResponseSchema)),
    importCommit: (
        rows: Array<Partial<ImportRow> & { id?: Id }>,
        accountId: Id | null = null,
    ): Promise<ImportResult> =>
        apiFetch("/api/import/commit", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rows, accountId }),
        }).then(json(importResultSchema)),
    connectionsAvailable: (): Promise<AvailableConnector[]> =>
        apiFetch("/api/connections/available").then(json(availableConnectorsSchema)),
    createConnection: (body: {
        payLoginId?: Id;
        bank: string;
        kind: string;
        credentials: Record<string, string>;
    }): Promise<IdResponse> =>
        apiFetch("/api/connections", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(json(connectionSchema)),
    deleteConnection: (id: Id): Promise<{ deleted: Id }> =>
        apiFetch(`/api/connections/${id}`, { method: "DELETE" }).then(json(deletedResponseSchema)),
    syncSchedule: (id: Id) =>
        apiFetch(`/api/connections/${id}/sync/schedule`).then(json(syncScheduleSchema.nullable())),
    setSyncSchedule: (id: Id, hours: 6 | 12 | 24) =>
        apiFetch(`/api/connections/${id}/sync/schedule`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ hours }),
        }).then(json(syncScheduleSchema)),
    deleteSyncSchedule: async (id: Id): Promise<void> => {
        const response = await apiFetch(`/api/connections/${id}/sync/schedule`, {
            method: "DELETE",
        });
        if (response.status !== 204) await json(z.never())(response);
    },
    browserPreview: async (id: Id, runId: string, signal: AbortSignal): Promise<Blob> => {
        const capture = () =>
            apiFetch(`/api/connections/${id}/sync/preview-image`, {
                method: "POST",
                cache: "no-store",
                headers: { "X-Sync-Run-Id": runId },
                signal,
            });
        let response = await capture();
        if (runId.startsWith("request:")) {
            for (const delay of [200, 500, 1000]) {
                if (response.status !== 409) break;
                await new Promise<void>((resolve) => setTimeout(resolve, delay));
                signal.throwIfAborted();
                response = await capture();
            }
        }
        const mediaType = response.headers
            .get("content-type")
            ?.split(";", 1)[0]
            ?.trim()
            .toLowerCase();
        if (!response.ok || mediaType !== "image/png")
            throw new Error("Browser preview unavailable");
        return response.blob();
    },
    syncProgress: (id: Id): Promise<SyncProgress | null> =>
        apiFetch(`/api/connections/${id}/sync/progress`).then(json(syncProgressSchema.nullable())),
    backgroundSync: (id: Id, command: SyncCommand): Promise<SyncResult | SyncProgress> => {
        const route =
            "runId" in command
                ? `sync/${encodeURIComponent(command.runId)}/resume`
                : "period" in command
                  ? "sync"
                  : "sms";
        return apiFetch(`/api/connections/${id}/${route}?background=true`, {
            method: "POST",
            ...("runId" in command
                ? {}
                : {
                      headers: {
                          "Content-Type": "application/json",
                          ...("key" in command && command.key !== undefined
                              ? { "Idempotency-Key": command.key }
                              : {}),
                      },
                      body: JSON.stringify(
                          "period" in command
                              ? { period: command.period, accountId: command.accountId }
                              : command,
                      ),
                  }),
        }).then(json(syncProgressSchema.or(syncResultSchema)));
    },
    previewSync: (id: Id, period: ManualSyncPeriod, accountId?: Id) =>
        apiFetch(`/api/connections/${id}/sync/preview`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ period, accountId }),
        }).then(json(syncPreviewSchema)),
    syncConnection: (
        id: Id,
        period?: ManualSyncPeriod,
        requestKey?: string,
        accountId?: Id,
    ): Promise<SyncResult> =>
        apiFetch(`/api/connections/${id}/sync`, {
            method: "POST",
            ...(period === undefined
                ? requestKey === undefined
                    ? {}
                    : { headers: { "X-Sync-Preview-Key": requestKey } }
                : {
                      headers: {
                          "Content-Type": "application/json",
                          ...(requestKey === undefined ? {} : { "Idempotency-Key": requestKey }),
                      },
                      body: JSON.stringify({ period, accountId }),
                  }),
        }).then(foregroundResult),
    submitConnectionSms: (id: Id, code: string, challengeId?: string): Promise<SyncResult> =>
        apiFetch(`/api/connections/${id}/sms`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ code, challengeId }),
        }).then(foregroundResult),
    cancelConnectionSync: (id: Id, runId?: string): Promise<{ cancelled: Id }> =>
        apiFetch(
            `/api/connections/${id}/cancel${runId !== undefined ? `?run_id=${encodeURIComponent(runId)}` : ""}`,
            { method: "POST" },
        ).then(json(cancelledResponseSchema)),
    authRegister: (email: string, password: string): Promise<User> =>
        apiFetch("/api/auth/register", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email, password }),
        }).then(json(userSchema)),
    authLogin: (email: string, password: string): Promise<{ access_token: string }> => {
        // OAuth2 password grant is form-encoded, username = email
        const form = new URLSearchParams();
        form.set("username", email);
        form.set("password", password);
        return apiFetch("/api/auth/token", {
            method: "POST",
            headers: { "Content-Type": "application/x-www-form-urlencoded" },
            body: form,
        }).then(json(authTokenSchema));
    },
    authMe: (token: string): Promise<User> =>
        apiFetch("/api/auth/me", {
            signal: AbortSignal.timeout(15000),
            headers: { Authorization: `Bearer ${token}` },
        }).then((response) => {
            beginLoad(response, token);
            return json(userSchema)(response);
        }),
    authPatchMe: (patch: Partial<Pick<User, "defaultAccountId" | "baseCurrency">>): Promise<User> =>
        apiFetch("/api/auth/me", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
        }).then(json(userSchema)),
    rates: (day?: string): Promise<{ rates: import("./types.js").ExchangeRate[] }> =>
        apiFetch(
            `/api/rates${day == null || day === "" ? "" : `?day=${encodeURIComponent(day)}`}`,
        ).then(
            json(
                z.strictObject({
                    day: z.string(),
                    baseCurrency: z.string(),
                    currencies: z.array(
                        z.strictObject({
                            code: z.string(),
                            name: z.string(),
                            symbol: z.string(),
                            minorUnits: z.number().int(),
                        }),
                    ),
                    rates: z.array(
                        z.strictObject({
                            code: z.string(),
                            rate: z.number(),
                            day: z.string().optional(),
                            source: z.string().optional(),
                            stale: z.boolean().optional(),
                        }),
                    ),
                }),
            ),
        ),
    refreshRates: (days = 0): Promise<{ repriced: number }> =>
        apiFetch(`/api/rates/refresh?days=${days}`, { method: "POST" }).then(
            json(
                z.strictObject({
                    stored: z.number().int().nonnegative(),
                    days: z.number().int().nonnegative(),
                    repriced: z.number().int().nonnegative(),
                }),
            ),
        ),
    setRate: (
        code: string,
        body: { rubPerUnit: number; day?: string | null },
    ): Promise<{ repriced: number }> =>
        apiFetch(`/api/rates/${encodeURIComponent(code)}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }).then(
            json(
                z.strictObject({
                    code: z.string(),
                    day: z.string(),
                    repriced: z.number().int().nonnegative(),
                }),
            ),
        ),
    exportXlsx: async () => {
        const r = await apiFetch("/api/export/xlsx");
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
        return r.blob();
    },
    workbookPreview: (file: File): Promise<WorkbookPreview> => {
        const form = new FormData();
        form.append("file", file);
        return apiFetch("/api/import/workbook/preview", { method: "POST", body: form }).then(
            json(workbookPreviewSchema),
        );
    },
    publishAnnouncement(
        draft: { id: string; title: string; message: string },
        session: string | null,
    ) {
        return apiFetch(
            "/api/admin/announcements",
            {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(draft),
            },
            session,
        ).then(json(z.strictObject({ recipients: z.number() }), session));
    },
    announcements(session: string | null) {
        return apiFetch("/api/announcements", {}, session).then(
            json(
                z.array(
                    z.strictObject({
                        id: z.string(),
                        title: z.string(),
                        message: z.string(),
                        time: z.number(),
                        read: z.boolean(),
                    }),
                ),
                session,
            ),
        );
    },
    markAnnouncements(ids: string[], read: boolean, session: string | null) {
        return apiFetch(
            "/api/announcements",
            {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ ids, read }),
            },
            session,
        ).then(json(okResponseSchema, session));
    },
    dismissAnnouncement(id: string, session: string | null) {
        return apiFetch(
            `/api/announcements/${encodeURIComponent(id)}`,
            { method: "DELETE" },
            session,
        ).then(json(okResponseSchema, session));
    },
    adminOverview: (): Promise<AdminOverview> =>
        apiFetch("/api/admin/overview").then(json(adminOverviewSchema)),
    adminUsers: (): Promise<AdminUserSummary[]> =>
        apiFetch("/api/admin/users").then(json(z.array(adminUserSummarySchema))),
    adminUserDetail: (id: Id): Promise<AdminUserDetail> =>
        apiFetch(`/api/admin/users/${id}`).then(json(adminUserDetailSchema)),
    adminUserTransactions: (
        id: Id,
        { limit = 1000, offset = 0 }: { limit?: number; offset?: number } = {},
    ): Promise<AdminTransaction[]> =>
        apiFetch(`/api/admin/users/${id}/transactions?limit=${limit}&offset=${offset}`).then(
            json(z.array(adminTransactionSchema)),
        ),
    adminDeleteUserTransactions: (id: Id, ids: Id[]): Promise<{ deleted: number }> =>
        apiFetch(`/api/admin/users/${id}/transactions/delete`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids }),
        }).then(json(deletedCountResponseSchema)),
    adminActivity: (): Promise<AdminActivity> =>
        apiFetch("/api/admin/activity").then(json(adminActivitySchema)),
    adminSql: (sql: string, confirmWrite = false, dryRun = false): Promise<AdminSqlResult> =>
        apiFetch("/api/admin/sql", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ sql, confirmWrite, dryRun }),
        }).then(json(adminSqlResultSchema)),
    adminDeleteUser: (id: Id): Promise<OkResponse> =>
        apiFetch(`/api/admin/users/${id}`, { method: "DELETE" }).then(json(okResponseSchema)),
    workbookCommit: (
        file: File,
        mapping: Record<string, number>,
        budgetPolicy: string,
        remember = false,
    ): Promise<WorkbookResult> => {
        const form = new FormData();
        form.append("file", file);
        form.append("mapping", JSON.stringify(mapping));
        form.append("budgetPolicy", budgetPolicy);
        form.append("remember", String(remember));
        return apiFetch("/api/import/workbook/commit", { method: "POST", body: form }).then(
            json(workbookResultSchema),
        );
    },
};
