import { useEffect, useState, useLayoutEffect, useRef } from "react";
import { useDebouncedValue } from "@mantine/hooks";
import { FocusTrap } from "@mantine/core";
import { Notifications, notifications, notificationsStore } from "@mantine/notifications";
import { Bell, Check, ChevronLeft, TrashBin } from "@gravity-ui/icons";
import { neutralToast } from "./notify.js";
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
    const [feed, setFeed] = useState(() => {
        try {
            return entry
                .array()
                .parse(JSON.parse(localStorage.getItem(key) ?? "[]"))
                .slice(0, historyLimit);
        } catch {
            return [];
        }
    });
    useEffect(() => {
        try {
            localStorage.setItem(key, JSON.stringify(feed));
        } catch {
            /* Keep in-memory history if storage is unavailable. */
        }
    }, [key, feed]);
    useLayoutEffect(() => {
        let active = new Set<string>();
        const unsubscribe = notificationsStore.subscribe((state) => {
            const current = [...state.notifications, ...state.queue];
            const added = current
                .filter((item) => item.id != null && !active.has(item.id))
                .reverse()
                .map((item) => ({
                    id: item.id!,
                    title: typeof item.title === "string" ? item.title : "",
                    message: typeof item.message === "string" ? item.message : "",
                    color: item.color ?? neutralToast,
                    time: Date.now(),
                    read: false,
                }));
            active = new Set(current.map((item) => item.id!));
            if (added.length) setFeed((old) => [...added, ...old].slice(0, historyLimit));
        });
        return () => {
            unsubscribe();
            notifications.clean();
        };
    }, []);
    function mark(id: string, read = true) {
        setFeed((items) => items.map((item) => (item.id === id ? { ...item, read } : item)));
    }
    function remove(id: string) {
        notifications.hide(id);
        setFeed((items) => items.filter((item) => item.id !== id));
    }
    function readAll() {
        setFeed((items) => items.map((item) => ({ ...item, read: true })));
    }
    return { feed, mark, remove, readAll };
}

function day(time: number) {
    const date = new Date(time);
    const today = new Date();
    if (date.toDateString() === today.toDateString()) return "Today";
    today.setDate(today.getDate() - 1);
    if (date.toDateString() === today.toDateString()) return "Yesterday";
    return date.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}
function AnimatedNotifications({ mark }: { mark: (id: string) => void }) {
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
                if (previous === undefined || Math.abs(previous - target) < 0.5) continue;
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
        <div
            ref={host}
            onClickCapture={(e) => {
                if (!(e.target instanceof Element)) return;
                const card = e.target.closest(".mantine-Notification-root");
                if (card) mark(card.id);
            }}
        >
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
    const { feed, mark, remove, readAll } = useInbox(scope);
    const [open, setOpen] = useState(false);
    const [wasOpen] = useDebouncedValue(open, 420, { leading: true });
    const [onlyNew, filter] = useState(false);
    useEffect(() => {
        if (!open) return;
        function escape(event: KeyboardEvent) {
            if (event.key === "Escape") setOpen(false);
        }
        document.addEventListener("keydown", escape);
        return () => document.removeEventListener("keydown", escape);
    }, [open]);
    const unread = feed.filter((item) => !item.read);
    const items = open || wasOpen ? (onlyNew ? unread : feed) : [];
    return (
        <>
            <AnimatedNotifications mark={mark} />
            <div className="inbox-shade" data-open={open} onClick={() => setOpen(false)} />
            <FocusTrap active={open}>
                <div
                    className="inbox-track"
                    data-open={open}
                    role={open ? "dialog" : undefined}
                    aria-modal={open || undefined}
                    aria-label={open ? "Notifications" : undefined}
                >
                    <button
                        className="glass inbox-tab"
                        aria-label={
                            open ? "Close notifications" : `Notifications, ${unread.length} unread`
                        }
                        aria-expanded={open}
                        onClick={() => {
                            if (!open) filter(false);
                            setOpen(!open);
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
                            {items.length === 0 && (
                                <div className="inbox-empty">
                                    <Bell width={28} height={28} />
                                    <p>{onlyNew ? "All caught up" : "No notifications yet"}</p>
                                </div>
                            )}
                            {items.map((item, index) => {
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
                                            style={{
                                                ["--notification-color" as string]: item.color,
                                            }}
                                            onClick={() => mark(item.id)}
                                        >
                                            <strong>
                                                <i className="inbox-dot" aria-hidden={item.read} />
                                                {item.title}
                                            </strong>
                                            <p>{item.message}</p>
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
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        mark(item.id, !item.read);
                                                    }}
                                                >
                                                    <Check />
                                                </button>
                                                <button
                                                    aria-label="Delete notification"
                                                    title="Delete notification"
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        remove(item.id);
                                                    }}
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
