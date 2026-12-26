import { describe, expect, it } from "vitest";
import {
    authTokenSchema,
    snapshotSchema,
    syncResultSchema,
    transactionCreateSchema,
} from "./apiSchemas.js";

const snapshot = {
    baseCurrency: "RUB",
    rates: [
        {
            code: "USD",
            rate: 90,
            day: "2026-11-18",
            source: "cbr",
            stale: false,
        },
    ],
    accounts: [
        {
            id: 1,
            name: "Cash",
            type: "cash",
            icon: "wallet",
            color: "#000000",
            iconImage: null,
            currency: "RUB",
            sort: 1,
            archived: false,
            openingBalance: 0,
            openingBaseAmount: 0,
            openingDate: null,
            connectionId: null,
            bankRef: "",
            cardTails: [],
        },
    ],
    groups: [{ id: 1, name: "Living", sort: 1, kind: "expense" }],
    categories: [
        {
            id: 1,
            groupId: 1,
            name: "Food",
            keywords: "",
            sort: 1,
            archived: false,
            goalTarget: null,
            goalStatus: null,
            goalTargetDate: null,
        },
    ],
    transactions: [
        {
            id: 1,
            date: "2026-06-10T12:00:00",
            amount: -100,
            currency: "RUB",
            baseAmount: -100,
            accountAmount: -100,
            description: "Lunch",
            bankCategory: "",
            mcc: "",
            categoryId: 1,
            accountId: 1,
            transferId: null,
            comment: "",
            source: "manual",
            hidden: false,
            splits: [],
            refundOfId: null,
            refundIds: [],
            refundAmounts: {},
        },
    ],
    transactionsTotal: 1,
    transfers: [
        {
            id: "transfer-1",
            out_tx_id: 1,
            in_tx_id: 2,
            origin: "manual",
            note: "",
            created_at: "2026-06-10T12:00:00",
        },
    ],
    budgets: [{ categoryId: 1, year: 2026, month: 6, amount: 10_000 }],
    connections: [],
};

describe("API runtime contracts", () => {
    it("accepts a complete snapshot response", () => {
        expect(snapshotSchema.parse(snapshot)).toMatchObject({
            ...snapshot,
            transfers: [
                {
                    id: "transfer-1",
                    outTxId: 1,
                    inTxId: 2,
                    origin: "manual",
                    note: "",
                    createdAt: "2026-06-10T12:00:00",
                },
            ],
        });
    });

    it.each(["currency", "baseAmount", "accountAmount"])(
        "rejects a transaction without %s",
        (field) => {
            const malformed = structuredClone(snapshot);
            Object.assign(malformed.transactions[0]!, { [field]: undefined });
            expect(() => snapshotSchema.parse(malformed)).toThrow();
        },
    );

    it("rejects unknown fields at nested boundaries", () => {
        const malformed = structuredClone(snapshot);
        Object.assign(malformed.transactions[0]!, { unexpected: true });

        expect(() => snapshotSchema.parse(malformed)).toThrow();
    });

    it("rejects invalid nested values", () => {
        const malformed = structuredClone(snapshot);
        malformed.budgets[0]!.month = 13;

        expect(() => snapshotSchema.parse(malformed)).toThrow();
    });

    it("rejects misspelled domain values", () => {
        const malformed = structuredClone(snapshot);
        malformed.transactions[0]!.source = "unknown_source";

        expect(() => snapshotSchema.parse(malformed)).toThrow();
    });

    it.each([
        { date: "2026-01-01T00:00:00", amount: Number.MIN_SAFE_INTEGER, accountId: 1 },
        { date: "2026-01-01T00:00:00+14:00", amount: Number.MAX_SAFE_INTEGER, accountId: 1 },
    ])("accepts browser-safe transaction boundaries", (body) => {
        expect(transactionCreateSchema.parse(body)).toEqual(body);
    });

    it("requires the complete OAuth token response", () => {
        expect(() => authTokenSchema.parse({ access_token: "token" })).toThrow();
        expect(authTokenSchema.parse({ access_token: "token", token_type: "bearer" })).toEqual({
            access_token: "token",
            token_type: "bearer",
        });
    });

    it("keeps requested periods distinct from returned transaction dates", () => {
        const source = {
            accountId: 1,
            requested: { start: "2024-02-29", end: "2024-03-01" },
            outcome: "partial",
        };
        const result = {
            status: "connected",
            inserted: 0,
            skipped: 0,
            dateFrom: null,
            dateTo: null,
            accounts: [],
            unmappedTails: [],
            periods: [source],
        };
        expect(syncResultSchema.parse(result)).toEqual(result);
        for (const invalid of [
            { ...source, outcome: "unknown" },
            { ...source, checkpoint: "private" },
            { ...source, requested: { start: "2024-03-02", end: "2024-03-01" } },
        ]) {
            expect(() => syncResultSchema.parse({ ...result, periods: [invalid] })).toThrow();
        }
    });

    it("validates structured connector challenges", () => {
        const challenge = {
            status: "awaiting_sms",
            message: "A confirmation code was sent to your phone.",
            challenge: {
                kind: "code",
                prompt: "Enter the 4-digit code sent by Yandex Pay.",
                codeLength: 4,
                imageUrl: null,
                accounts: [],
                canResend: false,
            },
        };
        expect(syncResultSchema.parse(challenge)).toEqual(challenge);
        const scoped = { ...challenge, challengeId: "03fb6377-ac7c-4068-b048-56e7cd31244a" };
        expect(syncResultSchema.parse(scoped)).toEqual(scoped);
        expect(() =>
            syncResultSchema.parse({ status: "awaiting_sms", message: "code:4:legacy" }),
        ).toThrow();
    });
});
