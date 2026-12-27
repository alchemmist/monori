import { id, nullableId, connectionStatusSchema, count } from "./schemaFields.js";
import { z } from "zod";

const connectorParameterSchema = z
    .strictObject({
        name: z.string(),
        label: z.string(),
        secret: z.boolean(),
        required: z.boolean(),
        help: z.string().nullable(),
    })
    .transform(({ help, ...parameter }) => (help === null ? parameter : { ...parameter, help }));

export const availableConnectorsSchema = z.array(
    z.strictObject({
        bank: z.string(),
        kind: z.string(),
        label: z.string(),
        connectionParams: z.array(connectorParameterSchema),
        accountParams: z.array(connectorParameterSchema),
        scheduleSync: z.boolean().exactOptional(),
        backgroundSync: z.boolean().exactOptional(),
        archiveSync: z.boolean().exactOptional(),
        verifiedRefresh: z.boolean().exactOptional(),
        browserPreview: z.boolean().exactOptional(),
        manualPeriods: z
            .strictObject({
                timezone: z.string(),
                today: z.iso.date(),
                last_month_end: z.iso.date(),
                last_7_days: z.iso.date(),
                last_30_days: z.iso.date(),
                this_month: z.iso.date(),
                last_month: z.iso.date(),
                last_3_months: z.iso.date(),
                this_year: z.iso.date(),
            })
            .exactOptional(),
    }),
);

const requestedDates = z
    .strictObject({ start: z.iso.date(), end: z.iso.date() })
    .refine(({ start, end }) => start <= end);

export const syncPreviewSchema = z
    .array(z.strictObject({ accountId: id, requested: requestedDates.nullable() }))
    .refine((rows) => rows.some((row) => row.requested !== null));

const syncAccountSchema = z.strictObject({
    accountId: id,
    inserted: z.number().int().nonnegative(),
    skipped: z.number().int().nonnegative(),
    batchId: nullableId,
    dateFrom: z.string().nullable(),
    dateTo: z.string().nullable(),
});

const sourceResult = z.strictObject({
    accountId: id,
    requested: requestedDates,
    outcome: z.enum(["complete", "empty", "partial"]),
});

export const syncScheduleSchema = z
    .strictObject({
        hours: z.literal([6, 12, 24]),
        timezone: z.string().min(1),
        enabled: z.boolean(),
        outcome: z.enum([
            "scheduled",
            "retry_wait",
            "running",
            "completed",
            "confirmation_required",
            "partial",
            "failed",
            "interrupted",
        ]),
        nextAt: z.iso.datetime().nullable(),
    })
    .refine((value) => value.enabled === (value.nextAt !== null));

export const syncProgressSchema = z
    .strictObject({
        runId: z.uuid(),
        stage: z.enum([
            "running",
            "awaiting_user",
            "retry_wait",
            "completed",
            "partial",
            "failed",
            "cancelled",
            "interrupted",
        ]),
        sourceCount: z.int().positive(),
        committedSources: count,
        inserted: count,
        skipped: count,
        windows: z
            .strictObject({
                total: z.int().positive(),
                committed: count,
                last: sourceResult.nullable(),
            })
            .refine((w) => w.committed <= w.total)
            .exactOptional(),
    })
    .refine((p) => p.committedSources <= p.sourceCount);

export const receiptReportSchema = z.strictObject({
    new: count,
    matched: count,
    ambiguous: count,
    unmatched: count,
    skipped: count,
    cash_only: count,
    windows: z.array(count),
    conflicts: z.array(count),
});

const syncCompleteSchema = z.strictObject({
    receipts: receiptReportSchema.exactOptional(),
    periods: z.array(sourceResult).min(1).exactOptional(),
    status: connectionStatusSchema,
    inserted: z.number().int().nonnegative(),
    skipped: z.number().int().nonnegative(),
    accounts: z.array(syncAccountSchema),
    dateFrom: z.string().nullable(),
    dateTo: z.string().nullable(),
    unmappedTails: z.array(
        z.strictObject({ tail: z.string(), rows: z.number().int().nonnegative() }),
    ),
});

const syncStatusSchema = z.strictObject({
    challengeId: z.uuid().exactOptional(),
    status: connectionStatusSchema,
    message: z.string().nullable(),
    challenge: z
        .strictObject({
            kind: z.enum([
                "code",
                "captcha",
                "captcha_checkbox",
                "account",
                "pin",
                "year",
                "phrase",
            ]),
            accounts: z.array(z.string()).default([]),
            prompt: z.string(),
            codeLength: z.number().int().positive().nullable(),
            imageUrl: z.url().nullable(),
            canResend: z.boolean(),
        })
        .nullable(),
});

export const syncResultSchema = z.union([syncCompleteSchema, syncStatusSchema]);
