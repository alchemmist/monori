import { apiFetch, json, type OkResponse, type IdResponse } from "./apiTransport.js";
import type {
    AccountCreate,
    AccountPatch,
    ReconcileEvent,
    CategoryCreate,
    CategoryPatch,
    Id,
} from "./types.js";
import { z } from "zod";
import {
    deltaResponseSchema,
    entitySchema,
    okResponseSchema,
    transactionPageSchema,
} from "./apiSchemas.js";

export const catalogApi = {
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
};
