import { useCallback, useEffect, useRef, useState } from "react";
import { api, readToken } from "../api.js";
import { showToast } from "./notify.js";

type Items = Awaited<ReturnType<typeof api.announcements>>;

export function useAnnouncements(scope: string, open: boolean) {
    const [items, setItems] = useState<Items>([]);
    const [unavailable, setUnavailable] = useState(false);
    const version = useRef(0);
    const queue = useRef(Promise.resolve());
    const pending = useRef(0);
    const mounted = useRef(false);
    const [session] = useState(readToken);
    const current = useCallback(() => mounted.current && session === readToken(), [session]);
    const invalidate = useCallback(() => ++version.current, []);
    const refresh = useCallback(() => {
        if (scope === "demo" || document.hidden || !current() || pending.current > 0) return;
        const request = invalidate();
        void api
            .announcements(session)
            .then((result) => {
                if (!current() || request !== version.current) return;
                setItems(result);
                setUnavailable(false);
            })
            .catch(() => {
                if (current() && request === version.current) setUnavailable(true);
            });
    }, [scope, current, invalidate, session]);
    useEffect(() => {
        if (scope === "demo") return;
        mounted.current = true;
        refresh();
        const interval = window.setInterval(refresh, 60000);
        document.addEventListener("visibilitychange", refresh);
        window.addEventListener("monori:announcements", refresh);
        return () => {
            mounted.current = false;
            invalidate();
            window.clearInterval(interval);
            document.removeEventListener("visibilitychange", refresh);
            window.removeEventListener("monori:announcements", refresh);
        };
    }, [scope, refresh, invalidate]);
    useEffect(() => {
        if (open) refresh();
    }, [open, refresh]);

    function change(ids: string[], read: boolean | null) {
        if (!ids.length || !current()) return;
        invalidate();
        pending.current++;
        setItems((old) =>
            read == null
                ? old.filter((item) => !ids.includes(item.id))
                : old.map((item) => (ids.includes(item.id) ? { ...item, read } : item)),
        );
        queue.current = queue.current.then(async () => {
            try {
                if (!current()) return;
                if (read == null) {
                    for (const id of ids) {
                        if (!current()) return;
                        await api.dismissAnnouncement(id, session);
                    }
                } else {
                    for (let i = 0; i < ids.length && current(); i += 100) {
                        await api.markAnnouncements(ids.slice(i, i + 100), read, session);
                    }
                }
            } catch {
                if (current())
                    showToast({ title: "Could not update notification", theme: "danger" });
            } finally {
                pending.current--;
                if (pending.current === 0) refresh();
            }
        });
    }
    return { items, change, unavailable };
}
