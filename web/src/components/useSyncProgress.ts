import { useEffect, useState } from "react";
import { api } from "../api.js";
import { useStore } from "../store.js";
import type { Id, SyncProgress } from "../types.js";

export function useSyncProgress(connId: Id | null) {
    const load = useStore((s) => s.load);
    const [progress, setProgress] = useState<SyncProgress>();
    const [pollError, setPollError] = useState("");
    const runId = progress?.runId;
    const stage = progress?.stage;
    const active = stage === "running" || stage === "awaiting_user";
    useEffect(() => {
        if (connId == null || (stage !== undefined && !active && stage !== "retry_wait")) return;
        let disposed = false;
        let timer: number;
        let delay = stage === "retry_wait" ? 30000 : 1000;
        const poll = async () => {
            try {
                const next = await api.syncProgress(connId);
                if (disposed) return;
                if (runId !== undefined && next?.runId !== runId) {
                    setPollError("Sync changed. Reopen this dialog for the latest run.");
                    return;
                }
                setPollError("");
                if (!next) return;
                setProgress(next);
                if (next.stage !== stage && next.stage !== "running")
                    void load({ preserveView: true });
                if (next.stage === "running") delay = 1000;
                else if (next.stage === "awaiting_user") delay = 5000;
                else if (next.stage === "retry_wait") delay = 30000;
                else return;
            } catch {
                if (disposed) return;
                setPollError("Could not check sync progress. Retrying…");
                delay = Math.min(delay * 2, 30000);
            }
            timer = window.setTimeout(
                () => void poll(),
                document.hidden ? Math.max(delay, 15000) : delay,
            );
        };
        if (stage === undefined) void poll();
        else
            timer = window.setTimeout(
                () => void poll(),
                document.hidden ? Math.max(delay, 15000) : delay,
            );
        return () => {
            disposed = true;
            window.clearTimeout(timer);
        };
    }, [connId, stage, active, runId, load]);

    return { progress, setProgress, active, pollError, setPollError };
}
