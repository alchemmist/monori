import { useEffect, useState } from "react";
import { api } from "../api.js";
import { useStore } from "../store.js";
import type { Id, SyncProgress } from "../types.js";

export const RUN_CHANGED = "Sync changed. Reopen this dialog for the latest run.";

const intervals: Record<SyncProgress["stage"], number | null> = {
    running: 1000,
    awaiting_user: 5000,
    retry_wait: 30000,
    completed: null,
    failed: null,
    cancelled: null,
    partial: null,
    interrupted: null,
};

export type TrackedRun = SyncProgress & { connectionId: Id };

export function useSyncProgress(connId: Id | null) {
    const load = useStore((s) => s.load);
    const [progress, setProgress] = useState<TrackedRun>();
    const [pollError, setPollError] = useState("");
    const runId = progress?.runId;
    const stage = progress?.stage;
    const activeRun = stage === "running" || stage === "awaiting_user" ? progress : undefined;
    useEffect(() => {
        const interval = intervals[stage ?? "running"];
        if (connId == null || interval === null) return;
        let disposed = false;
        let timer: number;
        let delay = interval;
        function schedule() {
            timer = window.setTimeout(
                () => void poll(),
                document.hidden ? Math.max(delay, 15000) : delay,
            );
        }
        const poll = async () => {
            try {
                const next = await api.syncProgress(connId);
                if (disposed) return;
                if (runId !== undefined && next?.runId !== runId) {
                    setPollError(RUN_CHANGED);
                    return;
                }
                setPollError("");
                if (!next) return;
                setProgress({ ...next, connectionId: connId });
                if (next.stage !== stage) {
                    if (next.stage !== "running") void load({ preserveView: true });
                    return;
                }
                delay = interval;
            } catch {
                if (disposed) return;
                setPollError("Could not check sync progress. Retrying…");
                delay = Math.min(delay * 2, 30000);
            }
            schedule();
        };
        if (stage === undefined) void poll();
        else schedule();
        return () => {
            disposed = true;
            window.clearTimeout(timer);
        };
    }, [connId, stage, runId, load]);

    return { progress, setProgress, activeRun, pollError, setPollError };
}
