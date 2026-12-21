import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { showToast } from "./notify.js";

type Items = Awaited<ReturnType<typeof api.announcements>>;

export function useAnnouncements(scope: string, open: boolean) {
    const [items, setItems] = useState<Items>([]);
    const [unavailable, setUnavailable] = useState(false);
    const version = useRef(0);
    const queue = useRef(Promise.resolve());
    const pending = useRef(0);
    const [session] = useState(() => localStorage.getItem("monori_token"));
    const current = useCallback(() => session === localStorage.getItem("monori_token"), [session]);
    const invalidate = useCallback(() => ++version.current, []);
    const refresh = useCallback(() => {
        if (scope === "demo" || document.hidden || !current() || pending.current > 0) return;
        const request = invalidate();
        void api
            .announcements()
            .then((result) => {
                if (!current() || request !== version.current) return;
                setItems(result);
                setUnavailable(false);
            })
            .catch(() => {
                if (request === version.current) setUnavailable(true);
            });
    }, [scope, current, invalidate]);
    useEffect(() => {
        if (scope === "demo") return;
        refresh();
        const interval = window.setInterval(refresh, 60000);
        document.addEventListener("visibilitychange", refresh);
        window.addEventListener("monori:announcements", refresh);
        return () => {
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
                if (read == null) await api.dismissAnnouncement(ids[0]!);
                else await api.markAnnouncements(ids, read);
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
