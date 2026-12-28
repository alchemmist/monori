import { useLayoutEffect, useRef, useState } from "react";

const key = "monori.ledgerReload";

function reloadPosition(): number | null {
    try {
        const [navigation] = performance.getEntriesByType("navigation");
        if (
            !navigation ||
            !("type" in navigation) ||
            navigation.type !== "reload" ||
            new URL(navigation.name).pathname !== location.pathname
        )
            return null;
        const saved: unknown = JSON.parse(sessionStorage.getItem(key) ?? "null");
        return savedPosition(saved);
    } catch {
        return null;
    }
}

/** A document reload, unlike a router navigation, fires pagehide before mounting a new ledger. */
export function useLedgerReloadScroll(loading: boolean, incomplete = false) {
    const [initial] = useState(reloadPosition);
    const pending = useRef(initial);
    useLayoutEffect(() => {
        const previous = history.scrollRestoration;
        history.scrollRestoration = "manual";
        const clear = () => {
            try {
                sessionStorage.removeItem(key);
            } catch {
                /* Storage may be disabled. */
            }
        };
        clear();
        if (initial === null && window.scrollY) window.scrollTo({ top: 0 });
        const save = () => {
            try {
                sessionStorage.setItem(
                    key,
                    JSON.stringify({ href: location.href, top: pending.current ?? window.scrollY }),
                );
            } catch {
                /* Storage may be disabled. */
            }
        };
        const onShow = (event: PageTransitionEvent) => {
            if (!event.persisted) return;
            clear();
            pending.current = null;
            window.scrollTo({ top: 0 });
        };
        window.addEventListener("pagehide", save);
        window.addEventListener("pageshow", onShow);
        return () => {
            history.scrollRestoration = previous;
            window.removeEventListener("pagehide", save);
            window.removeEventListener("pageshow", onShow);
        };
    }, [initial]);

    useLayoutEffect(() => {
        if (pending.current === null) return;
        // Never clamp the target to an intermediate page. Wait for the final
        // virtual spacers and the measured row height to reach the DOM.
        const frame = loading
            ? null
            : requestAnimationFrame(() => {
                  if (pending.current === null) return;
                  window.scrollTo({ top: pending.current, behavior: "instant" });
                  if (!incomplete || Math.abs(window.scrollY - pending.current) < 1)
                      pending.current = null;
              });
        // If the user starts working while older rows load, do not move them later.
        const controller = new AbortController();
        const cancel = () => {
            pending.current = null;
            controller.abort();
        };
        for (const event of ["wheel", "touchstart", "pointerdown"]) {
            window.addEventListener(event, cancel, { signal: controller.signal, passive: true });
        }
        window.addEventListener(
            "keydown",
            (event) => {
                if (
                    [
                        "ArrowUp",
                        "ArrowDown",
                        "PageUp",
                        "PageDown",
                        "Home",
                        "End",
                        " ",
                        "Tab",
                    ].includes(event.key)
                )
                    cancel();
            },
            { signal: controller.signal },
        );
        return () => {
            if (frame !== null) cancelAnimationFrame(frame);
            controller.abort();
        };
    }, [loading, incomplete]);
    return initial !== null;
}

function savedPosition(saved: unknown) {
    if (
        saved === null ||
        typeof saved !== "object" ||
        !("href" in saved) ||
        saved.href !== location.href ||
        !("top" in saved)
    )
        return null;
    return typeof saved.top === "number" && Number.isFinite(saved.top) ? saved.top : null;
}
