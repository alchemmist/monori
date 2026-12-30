import { useCallback, useEffect, useState, useLayoutEffect, useRef } from "react";
import { useDebouncedValue, useHotkeys, useDisclosure } from "@mantine/hooks";
import { FocusTrap } from "@mantine/core";
import { Notifications, notifications } from "@mantine/notifications";
import { Bell, Check, ChevronLeft, TrashBin } from "@gravity-ui/icons";
import { listenToToasts, neutralToast } from "./notify.js";
import { useAnnouncements } from "./useAnnouncements.js";
import { z } from "zod";
import "./notifications.css";

const entry = z.object({
    id: z.string(),
    title: z.string(),
    message: z.string(),
    color: z.string(),
    time: z.number(),
    read: z.boolean(),
});
const historyLimit = 100;
function useInbox(scope: string) {
    const key = `monori:notifications:v1:${scope}`;
    type Feed = z.infer<typeof entry>[];
    const snapshot = useCallback((): Feed => {
        try {
            return entry
                .array()
                .parse(JSON.parse(localStorage.getItem(key) ?? "[]"))
                .slice(0, historyLimit);
        } catch {
            return [];
        }
    }, [key]);
    const [feed, renderFeed] = useState(snapshot);
    const pending = useRef(0);
    const [ready, setReady] = useState(false);
    const setFeed = useCallback(
        (change: (items: Feed) => Feed) => {
            pending.current++;
            renderFeed(change);
            // Serialize read-modify-write across tabs. Never replay a stale component snapshot.
            function persist() {
                try {
                    const next = change(snapshot());
                    localStorage.setItem(key, JSON.stringify(next));
                    if (pending.current === 1) renderFeed(next);
                } catch {
                    /* In-memory mode. */
                } finally {
                    pending.current--;
                }
            }
            if ("locks" in navigator) void navigator.locks.request(key, persist).catch(persist);
            else persist();
        },
        [key, snapshot],
    );
    useEffect(() => {
        function sync(event: StorageEvent) {
            if (event.key === key && pending.current === 0) renderFeed(snapshot());
        }
        window.addEventListener("storage", sync);
        return () => window.removeEventListener("storage", sync);
    }, [key, snapshot]);
    const mark = useCallback(
        (id: string, read = true) => {
            setFeed((items) => items.map((item) => (item.id === id ? { ...item, read } : item)));
        },
        [setFeed],
    );
    useLayoutEffect(() => {
        // The global Mantine store can outlive a session. Never adopt unowned cards.
        notifications.clean();
        setReady(true);
        const unsubscribe = listenToToasts({
            receive(toast) {
                const next = { ...toast, time: Date.now(), read: false };
                setFeed((items) => [next, ...items].slice(0, historyLimit));
            },
            read: mark,
        });
        return () => {
            unsubscribe();
            notifications.clean();
        };
    }, [mark, setFeed]);
    function remove(id: string) {
        notifications.hide(id);
        setFeed((items) => items.filter((item) => item.id !== id));
    }
    function readAll() {
        setFeed((items) => items.map((item) => ({ ...item, read: true })));
    }
    return { feed, mark, remove, readAll, ready };
}

function day(time: number) {
    const date = new Date(time);
    const today = new Date();
    if (date.toDateString() === today.toDateString()) return "Today";
    today.setDate(today.getDate() - 1);
    if (date.toDateString() === today.toDateString()) return "Yesterday";
    return date.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}
function AnimatedNotifications() {
    const host = useRef<HTMLDivElement>(null);
    useEffect(() => {
        const root = host.current!;
        const positions = new WeakMap<HTMLElement, number>();
        const motions = new WeakMap<HTMLElement, Animation>();
        // Observe actual removal, not the start of Mantine's exit transition.
        const observer = new MutationObserver(() => {
            for (const card of root.querySelectorAll<HTMLElement>(".mantine-Notification-root")) {
                const previous = positions.get(card);
                const top = card.getBoundingClientRect().top;
                const shift =
                    parseFloat(
                        getComputedStyle(card).getPropertyValue("translate").split(" ")[1] ?? "0",
                    ) || 0;
                const target = top - shift;
                positions.set(card, target);
                if (previous === undefined || previous === target) continue;
                // Continue from the visible position even during a burst. Mantine owns transform.
                motions.get(card)?.cancel();
                if (matchMedia("(prefers-reduced-motion: reduce)").matches) continue;
                motions.set(
                    card,
                    card.animate(
                        [{ translate: `0 ${previous + shift - target}px` }, { translate: "0 0" }],
                        { duration: 450, easing: "cubic-bezier(.22, .61, .36, 1)" },
                    ),
                );
            }
        });
        observer.observe(root, { childList: true, subtree: true });
        return () => observer.disconnect();
    }, []);
    return (
        <div ref={host}>
            <Notifications
                withinPortal={false}
                position="bottom-right"
                allowDragDismiss={false}
                allowScrollDismiss={false}
            />
        </div>
    );
}

export function NotificationCenter({ scope }: { scope: string }) {
    const local = useInbox(scope);
    const { ready } = local;
    const [onlyNew, filter] = useState(false);
    const tab = useRef<HTMLButtonElement>(null);
    const drag = useRef<{ id: number; y: number; offset: number } | null>(null);
    const dragged = useRef(false);
    const [open, { toggle, close }] = useDisclosure(false, {
        onOpen: () => filter(false),
        onClose: () => tab.current!.focus(),
    });
    const remote = useAnnouncements(scope, open);
    const feed = [
        ...local.feed,
        ...remote.items.map((item) => ({ ...item, color: "var(--m-chart-2)" })),
    ].sort((a, b) => b.time - a.time);
    function mark(id: string, read = true) {
        if (remote.items.some((item) => item.id === id)) remote.change([id], read);
        else local.mark(id, read);
    }
    function remove(id: string) {
        if (remote.items.some((item) => item.id === id)) remote.change([id], null);
        else local.remove(id);
    }
    function readAll() {
        local.readAll();
        remote.change(
            remote.items.filter((item) => !item.read).map((item) => item.id),
            true,
        );
    }
    const [wasOpen] = useDebouncedValue(open, 420);
    useHotkeys(open ? [["Escape", close]] : []);
    const unread = feed.filter((item) => !item.read);
    function displayItems() {
        return open || wasOpen ? (onlyNew ? unread : feed) : [];
    }

    const items = displayItems();
    function renderEmpty() {
        return (
            items.length === 0 &&
            !remote.unavailable && (
                <div className="inbox-empty">
                    <Bell width={28} height={28} />
                    <p>{onlyNew ? "All caught up" : "No notifications yet"}</p>
                </div>
            )
        );
    }
    return (
        <>
            {ready && <AnimatedNotifications />}
            <div className="inbox-shade" data-open={open} onClick={close} />
            <FocusTrap active={open}>
                <div
                    className="inbox-track"
                    data-open={open}
                    role={open ? "dialog" : undefined}
                    aria-modal={open ? true : undefined}
                    aria-label={open ? "Notifications" : undefined}
                >
                    <button
                        ref={tab}
                        className="glass inbox-tab"
                        aria-label={
                            open ? "Close notifications" : `Notifications, ${unread.length} unread`
                        }
                        aria-expanded={open}
                        onPointerDown={(event) => {
                            if (event.button !== 0 || drag.current) return;
                            const button = event.currentTarget;
                            button.setPointerCapture(event.pointerId);
                            dragged.current = false;
                            drag.current = {
                                id: event.pointerId,
                                y: event.clientY,
                                offset: event.clientY - button.getBoundingClientRect().top,
                            };
                        }}
                        onPointerMove={(event) => {
                            const start = drag.current;
                            if (!start || start.id !== event.pointerId) return;
                            if (!dragged.current && Math.abs(event.clientY - start.y) < 5) return;
                            dragged.current = true;
                            event.currentTarget.style.top = `clamp(0px, ${event.clientY - start.offset}px, 100% - 42px)`;
                        }}
                        onLostPointerCapture={(event) => {
                            if (drag.current?.id === event.pointerId) drag.current = null;
                        }}
                        onClick={(event) => {
                            if (!dragged.current || event.detail === 0) toggle();
                        }}
                    >
                        <ChevronLeft className="inbox-arrow" width={14} height={14} />
                        <Bell width={19} height={19} />
                        <i className="inbox-dot" aria-hidden={unread.length === 0} />
                    </button>
                    <div className="inbox-panel" inert={!open}>
                        <div className="inbox">
                            <header>
                                <h2>Notifications</h2>
                                <div className="inbox-tools">
                                    <button aria-pressed={!onlyNew} onClick={() => filter(false)}>
                                        All {feed.length}
                                    </button>
                                    <button aria-pressed={onlyNew} onClick={() => filter(true)}>
                                        Unread {unread.length}
                                    </button>
                                    <button disabled={unread.length === 0} onClick={readAll}>
                                        <Check />
                                        Mark all as read
                                    </button>
                                </div>
                            </header>
                            {remote.unavailable && (
                                <p role="status">Unable to refresh announcements.</p>
                            )}
                            {renderEmpty()}
                            {items.map((item, index) => {
                                const tint: React.CSSProperties & {
                                    "--notification-color": string;
                                } = { "--notification-color": item.color };
                                const action = item.read ? "Mark as unread" : "Mark as read";
                                return (
                                    <section key={item.id}>
                                        {(index === 0 ||
                                            day(items[index - 1]!.time) !== day(item.time)) && (
                                            <h3>{day(item.time)}</h3>
                                        )}
                                        <article
                                            className={
                                                "glass " +
                                                (item.color === neutralToast ? "" : "toast-tinted")
                                            }
                                            style={tint}
                                        >
                                            <div onClick={() => mark(item.id)}>
                                                <strong>
                                                    <i
                                                        className="inbox-dot"
                                                        aria-hidden={item.read}
                                                    />
                                                    {item.title}
                                                </strong>
                                                <p>{item.message}</p>
                                            </div>
                                            <footer>
                                                <time>
                                                    {new Date(item.time).toLocaleTimeString(
                                                        "en-GB",
                                                        {
                                                            hour: "2-digit",
                                                            minute: "2-digit",
                                                        },
                                                    )}
                                                </time>
                                                <button
                                                    aria-label={action}
                                                    title={action}
                                                    aria-pressed={item.read}
                                                    onClick={() => mark(item.id, !item.read)}
                                                >
                                                    <Check />
                                                </button>
                                                <button
                                                    aria-label="Delete notification"
                                                    title="Delete notification"
                                                    onClick={() => remove(item.id)}
                                                >
                                                    <TrashBin />
                                                </button>
                                            </footer>
                                        </article>
                                    </section>
                                );
                            })}
                        </div>
                    </div>
                </div>
            </FocusTrap>
        </>
    );
}
