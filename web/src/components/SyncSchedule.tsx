import { useEffect, useState } from "react";
import { Button } from "@mantine/core";
import { api } from "../api.js";
import type { Id } from "../types.js";
import { FSelect } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";

type Schedule = NonNullable<Awaited<ReturnType<typeof api.syncSchedule>>>;
const paused = {
    confirmation_required:
        "Automatic sync paused. Confirm access in Monori before enabling it again.",
    failed: "Automatic sync failed. Check the connection and sync manually first.",
    interrupted: "Automatic sync was interrupted. Check progress before enabling it again.",
    partial: "Automatic sync paused. Check for missing transactions with a manual sync.",
    running: "Automatic sync is running. Removing the schedule only stops future runs.",
    completed: "Automatic sync is paused by the server.",
    scheduled: "Automatic sync is paused by the server.",
    retry_wait: "Automatic retry is paused by the server.",
};

function scheduleStatus(schedule: Schedule | null): string {
    if (!schedule) return "Automatic sync is off.";
    if (schedule.nextAt === null) return paused[schedule.outcome];
    const label =
        schedule.outcome === "retry_wait"
            ? "Temporary read failure · Retry"
            : `Every ${schedule.hours} hours · Next`;
    return `${label}: ${new Date(schedule.nextAt).toLocaleString()} (local time)`;
}

export function SyncSchedule({
    id,
    available,
    receipts = false,
    disabled,
}: {
    id: Id;
    available: boolean;
    receipts?: boolean;
    disabled: boolean;
}) {
    const [schedule, setSchedule] = useState<Schedule | null>();
    const [draft, setDraft] = useState<Schedule["hours"]>();
    const hours = draft ?? schedule?.hours ?? 24;
    const [saving, setSaving] = useState(false);
    const [writeError, setWriteError] = useState("");
    const [readError, setReadError] = useState("");
    const error = writeError || readError;
    useEffect(() => {
        if (saving || writeError || schedule === null) return;
        if (schedule?.nextAt === null && schedule.outcome !== "running") return;
        let current = true;
        let timer: number;
        async function refresh() {
            try {
                const value = await api.syncSchedule(id);
                if (!current) return;
                setSchedule(value);
                setReadError("");
            } catch {
                if (!current) return;
                setReadError("Could not check automatic sync. Retrying…");
                timer = window.setTimeout(() => void refresh(), 30000);
            }
        }
        if (schedule === undefined) void refresh();
        else {
            const due = schedule.nextAt === null ? 0 : Date.parse(schedule.nextAt) - Date.now();
            timer = window.setTimeout(() => void refresh(), Math.max(30000, due));
        }
        return () => {
            current = false;
            window.clearTimeout(timer);
        };
    }, [id, schedule, saving, writeError]);
    async function save(remove: boolean) {
        setSaving(true);
        try {
            if (remove) {
                await api.deleteSyncSchedule(id);
                setSchedule(null);
            } else setSchedule(await api.setSyncSchedule(id, hours));
            setDraft(undefined);
            setReadError("");
            setWriteError("");
        } catch {
            setWriteError(
                remove
                    ? "Removal not confirmed. Reopen this tab to check the schedule."
                    : "Schedule not confirmed. Reopen this tab to check. A verified sync through today is required.",
            );
        } finally {
            setSaving(false);
        }
    }
    if (schedule === undefined) return error ? <div role="alert">{error}</div> : null;
    if (!available && !schedule) return null;
    function isLocked() {
        return disabled || saving || schedule?.outcome === "running" || error !== "";
    }

    const locked = isLocked();
    function renderControls(current: Exclude<typeof schedule, undefined>) {
        return (
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {available && (
                    <Button
                        type="button"
                        size="s"
                        variant="subtle"
                        disabled={locked || (current?.enabled === true && current.hours === hours)}
                        onClick={() => void save(false)}
                    >
                        {schedule?.enabled === true ? "Update interval" : "Enable schedule"}
                    </Button>
                )}
                {(current || error !== "") && (
                    <Button
                        type="button"
                        size="s"
                        variant="subtle"
                        disabled={saving}
                        onClick={() => void save(true)}
                    >
                        Remove schedule
                    </Button>
                )}
            </div>
        );
    }
    return (
        <section aria-label="Automatic sync" style={{ display: "grid", gap: 6, minWidth: 0 }}>
            <Txt block role="status">
                {error ? "Automatic sync status unknown." : scheduleStatus(schedule)}
            </Txt>
            {available && (
                <>
                    <FSelect
                        searchable={false}
                        label="Automatic sync interval"
                        value={String(hours)}
                        disabled={locked}
                        onChange={(value) => {
                            const next = Number(value);
                            if (next === 6 || next === 12 || next === 24)
                                setDraft(next === schedule?.hours ? undefined : next);
                        }}
                        data={[6, 12, 24].map((h) => ({
                            value: String(h),
                            label: `Every ${h} hours`,
                        }))}
                    />
                    <Txt caption tone="secondary">
                        {receipts
                            ? "Refresh FNS receipts using the saved session. The first run waits one full interval. FNS confirmation pauses the schedule."
                            : "Refresh all linked accounts using the saved session. The first run waits one full interval. Bank confirmation pauses the schedule."}
                    </Txt>
                </>
            )}
            {renderControls(schedule)}
            {error && <div role="alert">{error}</div>}
        </section>
    );
}
