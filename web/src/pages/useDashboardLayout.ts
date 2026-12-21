import { useEffect, useState } from "react";
import type { z } from "zod";
import { api, DashboardAccountChanged } from "../api.js";
import { dashboardLayoutSchema } from "../apiSchemas.js";

type Saved = z.infer<typeof dashboardLayoutSchema>;
export type Widget = Saved["items"][number];

function localItems(key: string): Widget[] {
    try {
        return dashboardLayoutSchema.shape.items.parse(
            JSON.parse(localStorage.getItem(key) ?? "[]"),
        );
    } catch {
        return [];
    }
}

async function readAccount(owner: string, key: string, signal: AbortSignal): Promise<Saved> {
    const current = await api.dashboardLayout(owner, signal);
    if (signal.aborted || current.revision !== 0) return current;
    const items = localItems(key);
    if (!items.length) return current;
    // Another device can win the first import between GET and PUT.
    return (
        (await api.saveDashboardLayout(owner, { revision: 0, items })) ??
        api.dashboardLayout(owner, signal)
    );
}

export function useDashboardLayout(owner: string) {
    const key = `monori.dashboard.layout.v1.${owner}`;
    const demo = owner === "demo";
    const [saved, setSaved] = useState<Saved | null>(() =>
        demo ? { revision: 0, items: localItems(key) } : null,
    );
    const [attempt, setAttempt] = useState(0);
    const [error, setError] = useState("");
    const [saving, setSaving] = useState(false);
    const [draft, setDraft] = useState<Widget[] | null>(null);

    useEffect(() => {
        if (demo) return;
        const controller = new AbortController();
        void readAccount(owner, key, controller.signal).then(
            (layout) => {
                if (!controller.signal.aborted) setSaved(layout);
            },
            () => {
                if (!controller.signal.aborted) setError("Could not load your dashboard layout.");
            },
        );
        return () => controller.abort();
    }, [attempt, demo, key, owner]);

    function cancel() {
        setDraft(null);
        setError("");
        if (demo) setSaved({ revision: 0, items: localItems(key) });
        else {
            setSaved(null);
            setAttempt((n) => n + 1);
        }
    }

    async function save(items: Widget[]) {
        if (!saved || saving) return;
        setSaving(true);
        setError("");
        try {
            if (demo) {
                if (JSON.stringify(localItems(key)) !== JSON.stringify(saved.items)) {
                    setError("Layout changed in another tab. Cancel to load the latest layout.");
                    return;
                }
                localStorage.setItem(key, JSON.stringify(items));
                setSaved({ revision: 0, items });
            } else {
                const next = await api.saveDashboardLayout(owner, {
                    revision: saved.revision,
                    items,
                });
                if (!next) {
                    setError(
                        "Layout changed on another device or tab. Cancel to load the latest layout.",
                    );
                    return;
                }
                setSaved(next);
            }
            setDraft(null);
        } catch (reason) {
            setError(
                reason instanceof DashboardAccountChanged
                    ? "Account changed. Reload the dashboard."
                    : "Could not save your dashboard layout. Please try again.",
            );
        } finally {
            setSaving(false);
        }
    }
    return { saved, draft, setDraft, saving, save, cancel, error };
}
