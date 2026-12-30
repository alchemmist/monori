export {
    availableConnectorsSchema,
    syncPreviewSchema,
    syncScheduleSchema,
    syncProgressSchema,
    receiptReportSchema,
    syncResultSchema,
} from "./syncSchemas.js";
import { id, nullableId, connectionStatusSchema } from "./schemaFields.js";
import { z } from "zod";
export { connectionStatusSchema } from "./schemaFields.js";

const widgetSchema = z
    .object({
        i: z
            .string()
            .min(1)
            .max(128)
            .regex(/^[a-zA-Z0-9:_-]+$/),
        x: z.number().min(0).lt(48).multipleOf(0.5),
        y: z.number().min(0).max(100000),
        w: z.number().min(1).max(48).multipleOf(0.5),
        h: z.number().positive().max(10000),
    })
    .refine(({ x, w }) => x + w <= 48);
export const dashboardLayoutSchema = z.object({
    revision: z.int().nonnegative(),
    items: widgetSchema
        .array()
        .max(1000)
        .refine((items) => new Set(items.map(({ i }) => i)).size === items.length),
});

export const accountTypeSchema = z.enum(["card", "cash", "savings", "other"]);
export const categoryGroupKindSchema = z.enum(["income", "expense", "goal"]);

export const transactionSourceSchema = z.enum([
    "manual",
    "recurring",
    "import",
    "sync",
    "transfer",
    "adjustment",
    "workbook",
    "sheets",
]);
function isTransactionDate(value: string): boolean {
    return (
        z.iso.date().safeParse(value).success ||
        z.iso.datetime({ offset: true, local: true }).safeParse(value).success
    );
}

const transactionDateSchema = z.string().refine(isTransactionDate);
export const transactionCreateSchema = z.strictObject({
    date: transactionDateSchema,
    amount: z.number().refine(Number.isSafeInteger),
    accountId: id,
    description: z.string().optional(),
    currency: z.string().optional(),
    card: z.string().optional(),
    bankCategory: z.string().optional(),
    mcc: z.string().optional(),
    categoryId: nullableId.optional(),
    comment: z.string().optional(),
});
export const recurringScheduleSchema = z.strictObject({
    id,
    accountId: id,
    categoryId: nullableId,
    payee: z.string(),
    description: z.string(),
    amount: z.int(),
    frequency: z.enum(["daily", "weekly", "monthly", "yearly"]),
    interval: z.int().min(1).max(366),
    startDate: z.iso.date(),
    nextDate: z.iso.date(),
    endDate: z.iso.date().nullable(),
    autoCreate: z.boolean(),
    active: z.boolean(),
});
export const recurringBodySchema = recurringScheduleSchema
    .omit({ id: true, nextDate: true, active: true })
    .refine(({ amount }) => amount !== 0, { path: ["amount"], error: "Amount must not be zero" })
    .refine(({ startDate, endDate }) => endDate === null || startDate <= endDate, {
        path: ["endDate"],
        error: "End date must not precede start date",
    });
export const recurringResponseSchema = z.strictObject({
    rows: z.array(recurringScheduleSchema),
    createdTransactionIds: z.array(id),
    dueReminders: z.array(
        z.strictObject({
            recurringId: id,
            dueDate: z.iso.date(),
            snapshot: recurringScheduleSchema,
        }),
    ),
    materializationTruncated: z.boolean(),
});
export const goalStatusSchema = z.enum(["active", "achieved", "archived"]);

export const accountSchema = z.strictObject({
    id,
    name: z.string(),
    type: accountTypeSchema,
    icon: z.string(),
    color: z.string(),
    iconImage: z.string().nullable(),
    currency: z.string(),
    sort: z.number(),
    archived: z.boolean(),
    offBudget: z.boolean().default(false),
    openingBalance: z.number(),
    openingDate: z.string().nullable(),
    connectionId: nullableId,
    bankRef: z.string(),
    cardTails: z.array(z.string()),
});

export const categoryGroupSchema = z.strictObject({
    id,
    name: z.string(),
    sort: z.number(),
    kind: categoryGroupKindSchema,
});

export const categorySchema = z.strictObject({
    id,
    groupId: id,
    name: z.string(),
    keywords: z.string(),
    sort: z.number(),
    archived: z.boolean(),
    goalTarget: z.number().nullable(),
    goalStatus: goalStatusSchema.nullable(),
    goalTargetDate: z.string().nullable(),
});

export const transactionSplitSchema = z.strictObject({
    uid: z.string().nullable().optional(),
    id,
    categoryId: id,
    amount: z.number(),
    comment: z.string(),
});

export const transactionSchema = z.strictObject({
    id,
    date: z.string(),
    amount: z.number(),
    description: z.string(),
    currency: z.string().optional(),
    card: z.string().optional(),
    bankCategory: z.string(),
    bankUrl: z.string().optional(),
    mcc: z.string(),
    categoryId: nullableId,
    accountId: id,
    transferId: z.string().nullable(),
    comment: z.string(),
    source: transactionSourceSchema,
    hidden: z.boolean(),
    splits: z.array(transactionSplitSchema),
    refundOfId: nullableId,
    refundPartId: z.string().optional(),
    refundIds: z.array(id),
    refundAmounts: z.record(z.string(), z.number().int()),
});

export const budgetCellSchema = z.strictObject({
    categoryId: id,
    year: z.number().int(),
    month: z.number().int().min(1).max(12),
    amount: z.number(),
});

export const transferSchema = z
    .strictObject({
        id: z.string(),
        out_tx_id: id,
        in_tx_id: id,
        origin: z.string(),
        note: z.string(),
        created_at: z.string(),
    })
    .transform(({ out_tx_id: outTxId, in_tx_id: inTxId, created_at: createdAt, ...transfer }) => ({
        ...transfer,
        outTxId,
        inTxId,
        createdAt,
    }));

export const connectionSchema = z.strictObject({
    id,
    bank: z.string(),
    kind: z.string(),
    status: connectionStatusSchema,
    lastSync: z.string().nullable(),
    lastError: z.string().nullable(),
    hasCredentials: z.boolean(),
    createdAt: z.string(),
    updatedAt: z.string(),
});

export const snapshotSchema = z.strictObject({
    accounts: z.array(accountSchema),
    groups: z.array(categoryGroupSchema),
    categories: z.array(categorySchema),
    transactions: z.array(transactionSchema),
    transactionsTotal: z.number().int().nonnegative(),
    transfers: z.array(transferSchema),
    budgets: z.array(budgetCellSchema),
    connections: z.array(connectionSchema),
});

export const transactionPageSchema = z.strictObject({
    total: z.number().int().nonnegative(),
    rows: z.array(transactionSchema),
});

export const userSchema = z.strictObject({
    id,
    email: z.email(),
    createdAt: z.string(),
    isAdmin: z.boolean(),
    lastLogin: z.string().nullable(),
    defaultAccountId: nullableId,
});

export const authTokenSchema = z.strictObject({
    access_token: z.string().min(1),
    token_type: z.literal("bearer"),
});
export const entitySchema = z.strictObject({ id });
export const okResponseSchema = z.strictObject({ ok: z.boolean() });
export const setResponseSchema = z.strictObject({ set: z.number().int().nonnegative() });
export const deltaResponseSchema = z.strictObject({ delta: z.number() });
export const transferIdResponseSchema = z
    .strictObject({ transfer_id: z.string().min(1) })
    .transform(({ transfer_id: transferId }) => ({ transferId }));
export const splitsResponseSchema = z.strictObject({ splits: z.array(transactionSplitSchema) });
export const refundLinkResponseSchema = z.strictObject({
    ok: z.boolean(),
    refundOfId: id,
    refundPartId: z.string().nullable().optional(),
    categoryId: nullableId,
});
export const refundUnlinkResponseSchema = z.strictObject({
    ok: z.boolean(),
    categoryId: nullableId,
});
export const refundSuggestionsResponseSchema = z.strictObject({
    rows: z.array(transactionSchema),
});
export const deletedResponseSchema = z.strictObject({ deleted: id });
export const cancelledResponseSchema = z.strictObject({ cancelled: id });

const transferCandidateSchema = z
    .strictObject({
        out_tx_id: id,
        in_tx_id: id,
        amount: z.number(),
        days: z.number().int().nonnegative(),
        hint: z.boolean(),
        mismatch: z.boolean(),
    })
    .transform(({ out_tx_id: outTxId, in_tx_id: inTxId, ...candidate }) => ({
        ...candidate,
        outTxId,
        inTxId,
    }));

export const transferSuggestionsResponseSchema = z.strictObject({
    rows: z.array(transferCandidateSchema),
    transactions: z.array(transactionSchema),
});

const mergedTransferSchema = z
    .strictObject({
        id: z.string().min(1),
        out_tx_id: id,
        in_tx_id: id,
        amount: z.number(),
        days: z.number().int().nonnegative(),
        hint: z.boolean(),
        mismatch: z.boolean(),
    })
    .transform(({ out_tx_id: outTxId, in_tx_id: inTxId, ...transfer }) => ({
        ...transfer,
        outTxId,
        inTxId,
    }));

export const transferDetectionResponseSchema = z
    .strictObject({
        merged: z.array(mergedTransferSchema),
        suggested: z.number().int().nonnegative(),
    })
    .transform(({ merged, suggested }) => ({
        merged: merged.map((transfer) => transfer.id),
        suggested,
    }));

const importRowResponseSchema = z
    .strictObject({
        date: z.string(),
        amount: z.number(),
        description: z.string(),
        currency: z.string().optional(),
        bank_category: z.string(),
        mcc: z.string(),
        card: z.string(),
        accountId: nullableId,
        categoryId: nullableId,
        predictedCategoryId: nullableId,
        comment: z.string(),
        duplicate: z.boolean(),
        hash: z.string(),
    })
    .transform(({ bank_category: bankCategory, ...row }) => ({ ...row, bankCategory }));

const importErrorSchema = z.strictObject({
    line: z.number().int().positive(),
    error: z.string(),
    raw: z.string(),
});

export const importPreviewSchema = z.strictObject({
    rows: z.array(importRowResponseSchema),
    errors: z.array(importErrorSchema),
});
export const duplicatesResponseSchema = z.strictObject({
    duplicates: z.array(z.boolean()),
    predictions: z.array(z.strictObject({ categoryId: nullableId, comment: z.string() })),
});
export const importResultSchema = z.strictObject({
    inserted: z.number().int().nonnegative(),
    skipped: z.number().int().nonnegative(),
    transfersMerged: z.number().int().nonnegative(),
    transfersSuggested: z.number().int().nonnegative(),
});

const workbookErrorSchema = z
    .strictObject({ row: z.number().int().positive(), error: z.string() })
    .transform(({ row: line, error }) => ({ line, error }));
const workbookSlotSchema = z.strictObject({
    key: z.string(),
    marker: z.string(),
    currency: z.string(),
    transactions: z.number().int().nonnegative(),
});
export const workbookPreviewSchema = z.strictObject({
    groups: z.number().int().nonnegative(),
    categories: z.number().int().nonnegative(),
    transactions: z.number().int().nonnegative(),
    transactionsByYear: z.record(z.string(), z.number().int().nonnegative()),
    budgetCells: z.number().int().nonnegative(),
    accountSlots: z.array(workbookSlotSchema),
    warnings: z.array(z.string()),
    errors: z.array(workbookErrorSchema),
    budgetConflicts: z.number().int().nonnegative(),
});
export const workbookResultSchema = z.strictObject({
    groupsCreated: z.number().int().nonnegative(),
    categoriesCreated: z.number().int().nonnegative(),
    inserted: z.number().int().nonnegative(),
    skipped: z.number().int().nonnegative(),
    batches: z.array(
        z.strictObject({
            accountId: id,
            batchId: id,
            inserted: z.number().int().nonnegative(),
        }),
    ),
    budgetsWritten: z.number().int().nonnegative(),
    budgetsSkipped: z.number().int().nonnegative(),
    warnings: z.array(z.string()),
    errors: z.array(workbookErrorSchema),
    cardTailsBound: z.number().int().nonnegative(),
});

const nonnegativeInt = z.number().int().nonnegative();
export const adminOverviewSchema = z.strictObject({
    totals: z.strictObject({
        users: nonnegativeInt,
        transactions: nonnegativeInt,
        accounts: nonnegativeInt,
        connections: nonnegativeInt,
    }),
    dbSizeBytes: nonnegativeInt,
    newUsers7d: nonnegativeInt,
    newUsers30d: nonnegativeInt,
    activeUsers7d: nonnegativeInt,
    registrations: z.array(z.strictObject({ month: z.string(), count: nonnegativeInt })),
});
const adminConnectionSchema = z.strictObject({
    status: connectionStatusSchema,
    lastSync: z.string().nullable(),
    lastError: z.string().nullable(),
});
export const adminUserSummarySchema = z.strictObject({
    id,
    email: z.email(),
    createdAt: z.string(),
    lastLogin: z.string().nullable(),
    isAdmin: z.boolean(),
    accounts: nonnegativeInt,
    transactions: nonnegativeInt,
    lastTransaction: z.string().nullable(),
    budgets: nonnegativeInt,
    connection: adminConnectionSchema.nullable(),
});
const adminTransactionSummarySchema = z.strictObject({
    id,
    date: z.string(),
    amount: z.number(),
    description: z.string(),
    account: z.string(),
    category: z.string().nullable(),
});
export const adminTransactionSchema = adminTransactionSummarySchema.extend({
    mcc: z.string(),
    comment: z.string(),
    source: transactionSourceSchema,
});
export const adminUserDetailSchema = z.strictObject({
    user: userSchema,
    accounts: z.array(
        z.strictObject({
            id,
            name: z.string(),
            type: accountTypeSchema,
            currency: z.string(),
            archived: z.boolean(),
            balance: z.number(),
            transactions: nonnegativeInt,
        }),
    ),
    recentTransactions: z.array(adminTransactionSummarySchema),
    featureUsage: z.array(z.strictObject({ feature: z.string(), count: nonnegativeInt })),
    recentLogins: z.array(z.string()),
});
export const adminActivitySchema = z.strictObject({
    features: z.array(z.strictObject({ feature: z.string(), count: nonnegativeInt })),
    daily: z.array(z.strictObject({ day: z.string(), count: nonnegativeInt })),
    recentLogins: z.array(z.strictObject({ email: z.email(), at: z.string() })),
});
const sqlCellSchema = z.union([z.number(), z.string(), z.null()]);
const adminSqlResultShape = {
    columns: z.array(z.string()),
    rows: z.array(z.array(sqlCellSchema)),
    rowCount: nonnegativeInt,
    truncated: z.boolean(),
    elapsedMs: z.number().nonnegative(),
};
export const adminSqlResultSchema = z.union([
    z.strictObject({ kind: z.enum(["read", "write"]), ...adminSqlResultShape }),
    z.strictObject({ kind: z.literal("dry"), ...adminSqlResultShape, wouldWrite: z.boolean() }),
]);
export const deletedCountResponseSchema = z.strictObject({ deleted: nonnegativeInt });

export const parseJson = async <Schema extends z.ZodType>(
    source: { json(): Promise<unknown> },
    schema: Schema,
): Promise<z.output<Schema>> => schema.parse(await source.json());
