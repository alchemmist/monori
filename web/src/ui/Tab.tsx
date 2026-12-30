import { submitOnEnter } from "./submitOnEnter.js";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, PointerEvent as ReactPointerEvent, ReactNode } from "react";
import { ChevronLeft, ChevronRight, Xmark } from "@gravity-ui/icons";
import { TAB_WIDTH, TAB_STRIP_WIDTH, registerTab, resizeTab, unregisterTab } from "./tabStack.js";
import { loadCollapsed, loadWidth, saveCollapsed, saveWidth } from "./tabPersist.js";

export interface TabCollapse {
    collapsed: boolean;
    onChange: (collapsed: boolean) => void;
}

interface TabProps {
    collapse?: TabCollapse | undefined;
    title: ReactNode;
    strip?: string;
    onClose: () => void;
    footer?: ReactNode;
    defaultCollapsed?: boolean;
    persistKey?: string;
    width?: number;
    children: ReactNode;
}

type TabStyle = CSSProperties & { "--ui-tab-w"?: string };

// a dragged tab stays between a tenth and nine tenths of the viewport: never so
// narrow it is unreadable, never so wide the app behind it is gone
const MIN_TAB_RATIO = 0.1;
const MAX_TAB_RATIO = 0.9;

/**
 * Tab — a dockable side panel that behaves like a real tab: it pins to the
 * right edge, collapses to a labeled strip and expands back, and the app stays
 * interactive behind it. Open tabs form a stack of cards along the right edge
 * (DOM order in TabHost: the first tab sits at the edge, later ones line up to its
 * left); collapsing one reflows the rest, since a collapsed tab only occupies
 * its strip width.
 *
 * Props:
 *  - title:      header text of the expanded tab
 *  - strip:      short label shown vertically on the collapsed strip
 *  - onClose:    called when the user closes the tab
 *  - footer:     optional node rendered pinned to the bottom (actions)
 *  - defaultCollapsed: start collapsed the first time (default false); after
 *                that the user's own collapse/expand is remembered
 *  - persistKey: storage key for that remembered state, defaulting to the strip
 *                label; give it an explicit value when several tabs of one kind
 *                can be open at once and should be remembered apart
 *  - width:      default expanded width as a percentage of the viewport, for
 *                tabs that need more than the default 420px card (the SQL
 *                console asks for 60). CSS still caps it at 90vw so the app
 *                stays visible.
 *
 * Every tab can be resized by dragging its left edge, between a tenth and nine
 * tenths of the viewport; the width is remembered under the same persistKey, so
 * the drag survives a reload and no call site has to opt in.
 *
 * Which tabs are open is persisted centrally by the store (see ui/tabPersist.js),
 * so a reload restores the stack without any tab having to ask for it.
 */

export default function Tab({
    title,
    strip = typeof title === "string" ? title : "Tab",
    onClose,
    footer,
    defaultCollapsed = false,
    collapse,
    persistKey,
    width,
    children,
}: TabProps) {
    const id = useId();
    const ref = useRef<HTMLElement>(null);
    const stateKey = persistKey ?? strip;
    const accessibleTitle = strip || (typeof title === "string" ? title : "Tab");
    const [localCollapsed, setCollapsed] = useState(() =>
        loadCollapsed(stateKey, defaultCollapsed),
    );
    const collapsed = collapse?.collapsed ?? localCollapsed;
    const [animating, setAnimating] = useState(false);
    // null means "never dragged" — the tab then keeps whatever width its own
    // `width` prop (or the CSS default) asks for
    const [dragged, setDragged] = useState(() => loadWidth(stateKey, null));
    const [resizing, setResizing] = useState(false);

    // Park collapsed cards at strip width after the slide.
    // ResizeObserver tracks real resizes, never intermediate animation frames.
    const folded = useRef(collapsed);
    useLayoutEffect(() => {
        const element = ref.current!;
        registerTab(id, folded.current ? TAB_STRIP_WIDTH + 1 : element.offsetWidth, element);
        const ro = new ResizeObserver(() => {
            if (!folded.current) resizeTab(id, element.offsetWidth);
        });
        ro.observe(element);
        return () => {
            ro.disconnect();
            unregisterTab(id);
        };
    }, [id]);

    useLayoutEffect(() => {
        if (folded.current === collapsed) return;
        folded.current = collapsed;
        resizeTab(id, collapsed ? TAB_STRIP_WIDTH + 1 : ref.current!.offsetWidth, true);
    }, [id, collapsed]);

    // closing the tab mid-drag must not leave the page unselectable
    useEffect(
        () => () => {
            document.body.style.userSelect = "";
            document.body.style.cursor = "";
        },
        [],
    );

    const toggle = (next: boolean) => {
        if (collapse) collapse.onChange(next);
        else {
            setCollapsed(next);
            saveCollapsed(stateKey, next);
        }
        setAnimating(!window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    };

    // `animating` gates pointer input; transitionend can be missed entirely
    // (reduced motion, interrupted/overridden transition), so never leave the
    // tab inert longer than the 0.16s transition could possibly last
    useEffect(() => {
        if (!animating) return undefined;
        const t = setTimeout(() => setAnimating(false), 220);
        return () => clearTimeout(t);
    }, [animating]);

    // dragging the left edge: the tab is pinned right, so pulling the pointer
    // left by N px widens it by N. The stack snaps to manual width changes.
    const startResize = (e: ReactPointerEvent<HTMLDivElement>) => {
        if (collapsed) return;
        e.preventDefault();
        const startX = e.clientX;
        const startW = ref.current?.offsetWidth ?? TAB_WIDTH;
        const min = window.innerWidth * MIN_TAB_RATIO;
        const max = window.innerWidth * MAX_TAB_RATIO;
        let next = startW;
        setResizing(true);
        e.currentTarget.setPointerCapture(e.pointerId);
        document.body.style.userSelect = "none";
        document.body.style.cursor = "ew-resize";

        const move = (ev: PointerEvent) => {
            next = Math.min(Math.max(startW + (startX - ev.clientX), min), max);
            setDragged(next);
        };
        const stop = () => {
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", stop);
            window.removeEventListener("pointercancel", stop);
            document.body.style.userSelect = "";
            document.body.style.cursor = "";
            setResizing(false);
            saveWidth(stateKey, next);
        };
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", stop);
        window.addEventListener("pointercancel", stop);
    };

    function tabClass() {
        return [
            "ui-tab",
            collapsed && "ui-tab_collapsed",
            animating && "ui-tab_animating",
            resizing && "ui-tab_resizing",
        ]
            .filter(Boolean)
            .join(" ");
    }

    const cls = tabClass();

    function tabWidth() {
        return dragged != null
            ? `${dragged}px`
            : width != null && width !== 0
              ? `${width}vw`
              : null;
    }

    const widthVar = tabWidth();

    const finishSlide = (event: React.TransitionEvent<HTMLElement>) => {
        if (event.currentTarget === event.target && event.propertyName === "transform")
            setAnimating(false);
    };
    function renderFooter() {
        return footer != null && footer !== false && <div className="ui-tab__footer">{footer}</div>;
    }
    return (
        <aside
            onKeyDown={submitOnEnter}
            ref={ref}
            className={cls}
            style={
                {
                    "--tab-strip": `${TAB_STRIP_WIDTH}px`,
                    ...(widthVar == null ? null : { "--ui-tab-w": widthVar }),
                } as TabStyle
            }
            onTransitionEnd={finishSlide}
            onTransitionCancel={finishSlide}
        >
            <div className="ui-tab__face">
                {!collapsed && (
                    <div
                        className="ui-tab__grip"
                        onPointerDown={startResize}
                        onDoubleClick={() => {
                            setDragged(null);
                            saveWidth(stateKey, null);
                        }}
                        title="Drag to resize — double-click to reset"
                        role="separator"
                        aria-orientation="vertical"
                    />
                )}
                <button
                    type="button"
                    className="ui-tab__strip"
                    onClick={() => toggle(false)}
                    title={`Expand ${accessibleTitle}`}
                    aria-label={`Expand ${accessibleTitle}`}
                    aria-hidden={!collapsed}
                    tabIndex={collapsed ? 0 : -1}
                >
                    <ChevronLeft width={16} height={16} />
                    <span className="ui-tab__strip-label">{strip || title}</span>
                </button>
                {/* collapsed content is only clipped visually — inert keeps keyboard
                focus and assistive tech out of the invisible controls */}
                <div className="ui-tab__inner" inert={collapsed || undefined}>
                    <div className="ui-tab__head">
                        <div className="ui-tab__title">{title}</div>
                        <div className="ui-tab__head-actions">
                            <button
                                type="button"
                                className="ui-tab__icon-btn"
                                onClick={() => toggle(true)}
                                title="Collapse — the app stays usable behind the tab"
                                aria-label={`Collapse ${accessibleTitle}`}
                            >
                                <ChevronRight width={16} height={16} />
                            </button>
                            <button
                                type="button"
                                className="ui-tab__icon-btn"
                                onClick={onClose}
                                title="Close"
                                aria-label={`Close ${accessibleTitle}`}
                            >
                                <Xmark width={16} height={16} />
                            </button>
                        </div>
                    </div>
                    <div className="ui-tab__content">{children}</div>
                    {renderFooter()}
                </div>
            </div>
        </aside>
    );
}
