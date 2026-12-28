import { apiFetch, json, type IdResponse } from "./apiTransport.js";
import type {
    Id,
    ManualSyncPeriod,
    SyncResult,
    SyncCommand,
    SyncProgress,
    AvailableConnector,
} from "./types.js";
import { z } from "zod";
import {
    availableConnectorsSchema,
    cancelledResponseSchema,
    connectionSchema,
    deletedResponseSchema,
    syncResultSchema,
    syncProgressSchema,
    syncScheduleSchema,
    syncPreviewSchema,
} from "./apiSchemas.js";
async function foregroundResult(response: Response): Promise<SyncResult> {
    const result = await json(syncResultSchema)(response);
    const run = z.uuid().safeParse(response.headers.get("X-Sync-Run-Id"));
    return run.success ? { ...result, cancelRunId: run.data } : result;
}

export const connectionsApi = {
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
    updateCredentials: (id: Id, credentials: Record<string, string>): Promise<IdResponse> =>
        apiFetch(`/api/connections/${id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ credentials }),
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
};
