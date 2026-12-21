import { useEffect, useMemo, useRef, useState } from "react";
import { ActionIcon, Button, Group } from "@mantine/core";
import { Grip, Pencil } from "@gravity-ui/icons";
import Grid, { cloneLayout, useContainerWidth, type Layout } from "react-grid-layout";
import "react-grid-layout/css/styles.css";
import { z } from "zod";
import AppDialog from "../ui/AppDialog.jsx";
import { widgetCard, type WidgetCard } from "./widgetCard.js";
import { StaticDashboard, useDashboardCards } from "./DashboardPage.jsx";
import { StaticAnalytics, useAnalyticsCards } from "./AnalyticsPage.jsx";
import { createResizeBehavior } from "./dashboardResize.js";
import { createDashboardScroll } from "./dashboardScroll.js";
import "./dashboardLayout.css";

// Persist quarter columns and 55px vertical units independently of viewport size.
const steps = 4,
    cols = 12 * steps,
    gap = 12,
    savedStride = 55;
const gridPitch = (width: number) => (width + gap) / cols;
const yearly = (item: Widget) => item.i.startsWith("year:");
function guides(width: number) {
    const pitch = gridPitch(width);
    const spacing = pitch / Math.round(pitch / gap);
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${width + gap}"><pattern id="dots" patternUnits="userSpaceOnUse" width="${spacing}" height="${spacing}"><circle cx="1" cy="1" r="1"/></pattern><rect width="100%" height="100%" fill="url(#dots)"/></svg>`;
    return `url("data:image/svg+xml,${encodeURIComponent(svg)}")`;
}
const geometry = z.object({
    i: z.string(),
    x: z
        .int()
        .min(0)
        .max(cols - 1),
    y: z.number().min(0).max(100000),
    w: z.int().min(1).max(cols),
    h: z.number().positive().max(10000),
});
type Widget = z.infer<typeof geometry>;

function load(key: string): Widget[] {
    try {
        return geometry.array().parse(JSON.parse(localStorage.getItem(key) ?? "[]"));
    } catch {
        return [];
    }
}

type Dashboard = ReturnType<typeof useDashboardCards>;
function dashboardLayout(cards: Dashboard, annual: ReturnType<typeof useAnalyticsCards>) {
    const nodes = new Map<string, WidgetCard>();
    const layout: Widget[] = [];
    function add(id: string, card: WidgetCard, w: number, h: number, x: number, y: number) {
        nodes.set(id, card);
        layout.push({ i: id, x: x * steps, y, w: w * steps, h });
    }
    const columns = Math.min(4, cards.balances.length);
    cards.balances.forEach((card, index) =>
        add(
            `account:${card.key}`,
            widgetCard(112, 90, card),
            12 / columns,
            2,
            (index % columns) * (12 / columns),
            Math.floor(index / columns) * 2,
        ),
    );
    const top = columns ? Math.ceil(cards.balances.length / columns) * 2 : 0;
    Object.entries(cards.metrics).forEach(([id, node], index) =>
        add(`metric:${id}`, node, 3, 2, (index % 4) * 3, top + Math.floor(index / 4) * 2),
    );
    function addCharts(
        prefix: string,
        charts: Record<string, WidgetCard>,
        y: number,
        wideIds: string[],
    ) {
        let x = 0;
        for (const [id, node] of Object.entries(charts)) {
            const wide = wideIds.includes(id);
            const key = `${prefix}:${id}`;
            const h =
                key === "chart:spending" || key === "chart:income"
                    ? 5
                    : id === "discipline"
                      ? 10
                      : id === "report"
                        ? 6
                        : 8;
            add(key, node, wide ? 12 : 6, h, x, y);
            x = wide || x === 6 ? 0 : 6;
            if (x === 0) y += h;
        }
    }
    addCharts("chart", cards.charts, top + 4, ["trend", "groups"]);
    Object.entries(annual.metrics).forEach(([id, node], index) =>
        add(`year:${id}`, node, 3, 2, (index % 4) * 3, Math.floor(index / 4) * 2),
    );
    addCharts("year", annual.charts, 4, [
        "plan",
        "categories",
        "sources",
        "discipline",
        "spending",
        "report",
    ]);
    return { nodes, layout };
}
type Props = Parameters<typeof useAnalyticsCards>[0] & { owner: string };
export default function DashboardLayout({ owner, ...props }: Props) {
    const { containerRef, width, mounted } = useContainerWidth();
    const key = `monori.dashboard.layout.v1.${owner}`;
    const [saved, setSaved] = useState(() => load(key));
    const [draft, setDraft] = useState<Widget[] | null>(null);
    const [error, setError] = useState("");
    const [confirmReset, setConfirmReset] = useState(false);
    const movable = draft !== null;
    const pitch = gridPitch(width);
    const scale = savedStride / pitch;
    const cards = useDashboardCards({ ...props, fluidDonuts: width >= 660 });
    const annual = useAnalyticsCards({ ...props, owner });
    const { nodes, layout: defaults } = dashboardLayout(cards, annual);
    function reconcile(source: Widget[]) {
        const positions = new Map(source.map((item) => [item.i, item]));
        return defaults.map((item) => positions.get(item.i) ?? item);
    }
    const items = reconcile(draft ?? saved);
    function limits(item: Widget) {
        const { minWidth, minHeight } = nodes.get(item.i)!;
        return {
            minW: Math.ceil((minWidth + gap) / pitch),
            minH: Math.ceil((minHeight + gap) / pitch),
        };
    }
    const gesture = useRef<{ width: number; layout: Layout } | null>(null);
    function beginMove(layout: Layout) {
        gesture.current = { width, layout: cloneLayout(layout) };
    }
    function move(layout: Layout) {
        const start = gesture.current;
        gesture.current = null;
        if (!movable || start?.width !== width) return;
        const before = new Map(start.layout.map((box) => [box.i, box]));
        const boxes = new Map(layout.map((box) => [box.i, box]));
        setDraft(
            (current) =>
                current &&
                reconcile(current).map((item) => {
                    const box = boxes.get(item.i);
                    const old = before.get(item.i);
                    if (!box || !old) return item;
                    // Do not persist rounding or minimum sizes imposed by the viewport.
                    return {
                        i: item.i,
                        x: box.x === old.x && box.w === old.w ? item.x : box.x,
                        y: box.y === old.y ? item.y : box.y / scale,
                        w: box.w === old.w ? item.w : box.w,
                        h: box.h === old.h ? item.h : box.h / scale,
                    };
                }),
        );
    }
    function save() {
        try {
            if (JSON.stringify(load(key)) !== JSON.stringify(saved)) {
                setError("Layout changed in another tab. Cancel to load the latest layout.");
                return;
            }
            localStorage.setItem(key, JSON.stringify(items));
            setSaved(items);
            setDraft(null);
            setError("");
        } catch {
            setError("Could not save this layout in your browser.");
        }
    }
    const guide = useMemo<(React.CSSProperties & { "--dash-grid-guides": string }) | undefined>(
        () => (movable && width >= 660 ? { "--dash-grid-guides": guides(width) } : undefined),
        [movable, width],
    );
    const main: Widget[] = [],
        annualItems: Widget[] = [];
    for (const item of items) (yearly(item) ? annualItems : main).push(item);
    const [scroll] = useState(createDashboardScroll);
    useEffect(() => {
        const stop = scroll.onDragStop;
        window.addEventListener("blur", stop);
        window.addEventListener("touchcancel", stop);
        return () => {
            stop();
            window.removeEventListener("blur", stop);
            window.removeEventListener("touchcancel", stop);
        };
    }, [scroll, movable, width]);
    const [mainResize] = useState(createResizeBehavior);
    const [annualResize] = useState(createResizeBehavior);
    function renderGrid(section: Widget[], resize: ReturnType<typeof createResizeBehavior>) {
        return (
            <div className={movable ? "dash-grid-edit" : ""} style={guide}>
                <Grid
                    width={width}
                    gridConfig={{
                        cols,
                        rowHeight: pitch - gap,
                        margin: [gap, gap],
                        containerPadding: [0, 0],
                    }}
                    dragConfig={{ enabled: movable, bounded: true, handle: ".dash-grid-grip" }}
                    onDragStart={beginMove}
                    onDrag={scroll.onDrag}
                    onDragStop={(layout) => {
                        scroll.onDragStop();
                        move(layout);
                    }}
                    compactor={resize.compactor}
                    onResizeStart={(...args) => {
                        beginMove(args[0]);
                        resize.onResizeStart(...args);
                    }}
                    onResize={resize.onResize}
                    onResizeStop={(...args) => {
                        resize.onResizeStop(...args);
                        move(args[0]);
                    }}
                    resizeConfig={{ enabled: movable, handles: ["se", "sw"] }}
                    layout={section.map((item) => {
                        const { i, x, y, w, h } = item;
                        const { minW, minH } = limits(item);
                        const span = Math.max(w, minW);
                        return {
                            i,
                            x: Math.min(x, cols - span),
                            y: Math.round(y * scale),
                            w: span,
                            h: Math.max(Math.round(h * scale), minH),
                            minW,
                            minH,
                        };
                    })}
                >
                    {section.map((item) => (
                        <div key={item.i} className="dash-grid-card">
                            {movable && (
                                <div className="dash-grid-tools">
                                    <Grip className="dash-grid-grip" />
                                </div>
                            )}
                            {nodes.get(item.i)?.node}
                        </div>
                    ))}
                </Grid>
            </div>
        );
    }
    if (!mounted) return <section ref={containerRef} />;
    if (width < 660)
        return (
            <section ref={containerRef}>
                <StaticDashboard cards={cards} />
                <StaticAnalytics cards={annual} />
            </section>
        );
    return (
        <section className="dash-grid" ref={containerRef}>
            <Group className="dash-head" justify="space-between" mb="md">
                <h1 className="page-title" style={{ margin: 0 }}>
                    Dashboard
                </h1>
                <Group gap="xs">
                    {cards.filter}
                    {draft ? (
                        <Group gap="xs">
                            <Button
                                variant="subtle"
                                c="var(--m-text-dim)"
                                onClick={() => setConfirmReset(true)}
                            >
                                Reset layout
                            </Button>
                            <Button
                                variant="default"
                                onClick={() => {
                                    setSaved(load(key));
                                    setDraft(null);
                                    setError("");
                                }}
                            >
                                Cancel
                            </Button>
                            <Button onClick={save}>Save</Button>
                        </Group>
                    ) : (
                        <ActionIcon
                            variant="default"
                            aria-label="Edit layout"
                            title="Edit layout"
                            onClick={() => setDraft(items)}
                        >
                            <Pencil />
                        </ActionIcon>
                    )}
                </Group>
            </Group>
            {confirmReset && (
                <AppDialog
                    title="Reset dashboard layout?"
                    onClose={() => setConfirmReset(false)}
                    applyText="Yes, reset"
                    applyDanger
                    onApply={() => {
                        setDraft(defaults);
                        setConfirmReset(false);
                    }}
                >
                    Restore all cards to their default positions and sizes? This will discard your
                    unsaved layout changes.
                </AppDialog>
            )}
            {error && <p role="alert">{error}</p>}
            {movable && <p>Drag a grip to move a card or either bottom corner to resize.</p>}
            {renderGrid(main, mainResize)}
            <div className="dash-section">
                {annual.heading}
                {renderGrid(annualItems, annualResize)}
            </div>
        </section>
    );
}
