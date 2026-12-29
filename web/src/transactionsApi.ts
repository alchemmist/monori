import { apiFetch, json, type OkResponse, type IdResponse } from "./apiTransport.js";
import type {
    Id,
    RecurringBody,
    Transaction,
    TransactionCreate,
    TransactionPage,
    TransactionPatch,
    TransactionSplit,
    TransferCreate,
    TransferReview,
    TransferPair,
    TransferSuggestion,
} from "./types.js";
import { z } from "zod";
import {
    deletedCountResponseSchema,
    entitySchema,
    okResponseSchema,
    recurringBodySchema,
    recurringResponseSchema,
    refundLinkResponseSchema,
    refundSuggestionsResponseSchema,
    refundUnlinkResponseSchema,
    splitsResponseSchema,
    transactionPageSchema,
    transactionCreateSchema,
    transferDetectionResponseSchema,
    transferIdResponseSchema,
    transferSuggestionsResponseSchema,
} from "./apiSchemas.js";
interface TransferResponse {
    transferId: string;
}

interface SplitResponse {
    splits: TransactionSplit[];
}

function deleteTransferWithLegs(transferId: string): Promise<{ deleted: number }> {
    return apiFetch(`/api/transfers/${transferId}/with-legs`, { method: "DELETE" }).then(
        json(deletedCountResponseSchema),
    );
}

export const transactionsApi = {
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
    linkRefund(
        id: Id,
        originalId: Id,
        partUid?: string,
        source?: TransactionSplit,
    ): Promise<{
        refundOfId: Id;
        refundPartId?: string | null | undefined;
        categoryId: Id | null;
    }> {
        return apiFetch(`/api/transactions/${id}/refund`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                originalId,
                partUid,
                sourceUid: source?.uid,
                sourceAmount: source?.amount,
            }),
        }).then(json(refundLinkResponseSchema));
    },
    unlinkRefund(id: Id): Promise<{ categoryId: Id | null }> {
        return apiFetch(`/api/transactions/${id}/refund`, { method: "DELETE" }).then(
            json(refundUnlinkResponseSchema),
        );
    },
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
    recurring: () => apiFetch("/api/recurring").then(json(recurringResponseSchema)),
    processRecurring: () =>
        apiFetch("/api/recurring/process", { method: "POST" }).then(json(recurringResponseSchema)),
    createRecurring: async (body: RecurringBody): Promise<IdResponse> =>
        apiFetch("/api/recurring", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(recurringBodySchema.parse(body)),
        }).then(json(entitySchema)),
    updateRecurring: async (id: Id, body: RecurringBody): Promise<OkResponse> =>
        apiFetch(`/api/recurring/${id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(recurringBodySchema.parse(body)),
        }).then(json(okResponseSchema)),
    acknowledgeReminder: async (id: Id, dueDate: string): Promise<OkResponse> =>
        apiFetch(`/api/recurring/${id}/reminders/${z.iso.date().parse(dueDate)}`, {
            method: "DELETE",
        }).then(json(okResponseSchema)),
    deleteRecurring: (id: Id): Promise<OkResponse> =>
        apiFetch(`/api/recurring/${id}`, { method: "DELETE" }).then(json(okResponseSchema)),
    convertToTransfer(id: Id, accountId: Id): Promise<TransferResponse> {
        return apiFetch(`/api/transfers/from-transaction/${id}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ accountId }),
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
};
