import { Button } from "@mantine/core";
import type { SyncProgress } from "../types.js";
import Txt from "../ui/Txt.jsx";

import "./SyncActivity.css";

export function SyncActivity() {
    return <div role="progressbar" aria-label="Bank sync in progress" className="sync-activity" />;
}

const labels = {
    running: "Sync in progress",
    retry_wait: "Temporary read failure. Check the automatic sync schedule for retry details.",
    awaiting_user: "Bank confirmation required",
    cancelled: "Sync stopped. Saved transactions were kept.",
    interrupted: "Sync interrupted",
    failed: "Sync failed",
    partial:
        "Partial sync. Some transactions may be missing. Start a new sync for a narrower period.",
    completed: "Sync finished",
};

export function SyncRunProgress({
    run,
    busy,
    onResume,
}: {
    run: SyncProgress;
    busy: boolean;
    onResume: () => void;
}) {
    const active = run.stage === "running" || run.stage === "awaiting_user";
    const last = run.windows?.last;
    function renderProgress() {
        return (
            run.stage !== "retry_wait" &&
            run.stage !== "running" &&
            run.stage !== "completed" &&
            run.stage !== "partial" && (
                <Button size="s" disabled={busy} onClick={onResume}>
                    {run.stage === "awaiting_user" ? "Continue sign-in" : "Resume sync"}
                </Button>
            )
        );
    }
    return (
        <div>
            <div role="status" aria-live="polite">
                <Txt block>{labels[run.stage]}</Txt>
                {run.stage === "running" && <SyncActivity />}
                <Txt block>
                    {run.inserted} saved · {run.skipped} duplicates skipped
                </Txt>
                <Txt block tone="secondary">
                    Sources finished: {run.committedSources} of {run.sourceCount}
                </Txt>
                {run.windows && (
                    <Txt block>
                        Windows saved: {run.windows.committed} of {run.windows.total}
                    </Txt>
                )}
                {last && (
                    <Txt block>
                        Last window: {last.requested.start} — {last.requested.end} ({last.outcome})
                    </Txt>
                )}
                {active && (
                    <Txt block caption>
                        Closing this tab does not stop the sync.
                    </Txt>
                )}
            </div>
            {renderProgress()}
        </div>
    );
}
