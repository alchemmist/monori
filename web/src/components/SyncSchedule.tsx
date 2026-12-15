import { useEffect, useState } from "react";
import { Button, NativeSelect } from "@mantine/core";
import { api } from "../api.js";
import type { Id } from "../types.js";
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
    disabled,
}: {
    id: Id;
    available: boolean;
    disabled: boolean;
}) {
    const [schedule, setSchedule] = useState<Schedule | null>();
    const [draft, setDraft] = useState<Schedule["hours"]>();
    const hours = draft ?? schedule?.hours ?? 24;
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState("");
    useEffect(() => {
        let current = true;
        void api.syncSchedule(id).then(
            (value) => {
                if (current) setSchedule(value);
            },
            () => {
                if (current)
                    setError("Could not check automatic sync. Reopen this dialog to retry.");
            },
        );
        return () => {
            current = false;
        };
    }, [id]);
    useEffect(() => {
        if (saving || error || !schedule) return;
        if (schedule.nextAt === null && schedule.outcome !== "running") return;
        const due = schedule.nextAt === null ? 0 : Date.parse(schedule.nextAt) - Date.now();
        let current = true;
        const timer = window.setTimeout(
            () => {
                void api.syncSchedule(id).then(
                    (value) => {
                        if (current) setSchedule(value);
                    },
                    () => {
                        if (current)
                            setError(
                                "Could not refresh automatic sync. Reopen this dialog to check the schedule.",
                            );
                    },
                );
            },
            Math.max(30000, due),
        );
        return () => {
            current = false;
            window.clearTimeout(timer);
        };
    }, [id, schedule, saving, error]);
    async function save(remove: boolean) {
        setSaving(true);
        try {
            if (remove) {
                await api.deleteSyncSchedule(id);
                setSchedule(null);
            } else setSchedule(await api.setSyncSchedule(id, hours));
            setDraft(undefined);
            setError("");
        } catch {
            setError(
                remove
                    ? "Removal not confirmed. Reopen this dialog to check the schedule."
                    : "Schedule not confirmed. Reopen this dialog to check. A verified sync through today is required.",
            );
        } finally {
            setSaving(false);
        }
    }
    if (schedule === undefined) return error ? <div role="alert">{error}</div> : null;
    if (!available && !schedule) return null;
    const locked = disabled || saving || schedule?.outcome === "running" || error !== "";
    return (
        <section aria-label="Automatic sync" style={{ display: "grid", gap: 6, minWidth: 0 }}>
            <Txt block role="status">
                {error ? "Automatic sync status unknown." : scheduleStatus(schedule)}
            </Txt>
            {available && (
                <>
                    <NativeSelect
                        label="Automatic sync interval"
                        value={String(hours)}
                        disabled={locked}
                        onChange={(e) => {
                            const next = Number(e.currentTarget.value);
                            if (next === 6 || next === 12 || next === 24)
                                setDraft(next === schedule?.hours ? undefined : next);
                        }}
                    >
                        {[6, 12, 24].map((h) => (
                            <option key={h} value={h}>
                                Every {h} hours
                            </option>
                        ))}
                    </NativeSelect>
                    <Txt caption tone="secondary">
                        Refresh all linked accounts using the saved session. The first run waits one
                        full interval. Bank confirmation pauses the schedule.
                    </Txt>
                </>
            )}
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {available && (
                    <Button
                        type="button"
                        size="s"
                        variant="subtle"
                        disabled={
                            locked || (schedule?.enabled === true && schedule.hours === hours)
                        }
                        onClick={() => void save(false)}
                    >
                        {schedule?.enabled === true ? "Update interval" : "Enable schedule"}
                    </Button>
                )}
                {(schedule || error !== "") && (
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
            {error && <div role="alert">{error}</div>}
        </section>
    );
}
