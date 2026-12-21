import { useCallback, useEffect, useRef, useState } from "react";
import { api, readToken } from "../api.js";
import { showToast } from "./notify.js";

type Items = Awaited<ReturnType<typeof api.announcements>>;

function apply(items: Items, ids: string[], read: boolean | null): Items {
    const selected = new Set(ids);
    return read == null
        ? items.filter((item) => !selected.has(item.id))
        : items.map((item) => (selected.has(item.id) ? { ...item, read } : item));
}

export function useAnnouncements(scope: string, open: boolean) {
    const [items, setItems] = useState<Items>([]);
    const [unavailable, setUnavailable] = useState(false);
    const version = useRef<symbol | null>(null);
    const queue = useRef(Promise.resolve());
    const confirmed = useRef<Items>([]);
    const pending = useRef<Array<{ ids: string[]; read: boolean | null }>>([]);
    const wasOpen = useRef(open);
    const mounted = useRef(false);
    const [session] = useState(readToken);
    const current = useCallback(() => mounted.current && session === readToken(), [session]);
    const refresh = useCallback(() => {
        if (document.hidden || !current() || pending.current.length > 0) return;
        const request = Symbol();
        version.current = request;
        void api
            .announcements(session)
            .then((result) => {
                if (!current() || request !== version.current) return;
                confirmed.current = result;
                setItems(result);
                setUnavailable(false);
            })
            .catch(() => {
                if (current() && request === version.current) setUnavailable(true);
            });
    }, [current, session]);
    useEffect(() => {
        if (scope === "demo") return;
        mounted.current = true;
        refresh();
        const interval = window.setInterval(refresh, 60000);
        document.addEventListener("visibilitychange", refresh);
        window.addEventListener("monori:announcements", refresh);
        return () => {
            mounted.current = false;
            window.clearInterval(interval);
            document.removeEventListener("visibilitychange", refresh);
            window.removeEventListener("monori:announcements", refresh);
        };
    }, [scope, refresh]);
    useEffect(() => {
        if (open && !wasOpen.current) refresh();
        wasOpen.current = open;
    }, [open, refresh]);

    function change(ids: string[], read: boolean | null) {
        if (!ids.length || !current()) return;
        version.current = null;
        pending.current.push({ ids, read });
        setItems((old) => apply(old, ids, read));
        queue.current = queue.current
            .then(async () => {
                try {
                    if (read == null) {
                        for (const id of ids) {
                            if (!current()) return;
                            await api.dismissAnnouncement(id, session);
                            confirmed.current = apply(confirmed.current, [id], null);
                        }
                    } else {
                        for (let i = 0; i < ids.length && current(); i += 100) {
                            const batch = ids.slice(i, i + 100);
                            await api.markAnnouncements(batch, read, session);
                            confirmed.current = apply(confirmed.current, batch, read);
                        }
                    }
                } catch {
                    if (current())
                        showToast({ title: "Could not update notification", theme: "danger" });
                } finally {
                    pending.current.shift();
                    setItems(
                        pending.current.reduce(
                            (state, op) => apply(state, op.ids, op.read),
                            confirmed.current,
                        ),
                    );
                    refresh();
                }
            })
            .catch(() => {
                if (current()) setUnavailable(true);
            });
    }
    return { items, change, unavailable };
}
