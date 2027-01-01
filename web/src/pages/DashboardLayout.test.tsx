import { act, fireEvent, waitFor, within } from "@testing-library/react";
import type { GridLayoutProps } from "react-grid-layout";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { computeRange } from "../engine/budget.js";
import { renderUI, resetStore, screen, seed, tx } from "../test/render.jsx";
import DashboardLayout from "./DashboardLayout.jsx";
import { fitNumber } from "./widgetCard.js";

const viewport = vi.hoisted(() => ({ width: 1188, mounted: true }));
vi.mock("react-grid-layout", async (importOriginal) => ({
    ...(await importOriginal<typeof import("react-grid-layout")>()),
    useContainerWidth: () => viewport,
    default: ({
        children,
        layout = [],
        onDragStart,
        onDragStop,
        onResizeStart,
        onResizeStop,
        dragConfig,
    }: GridLayoutProps) => (
        <div data-testid="grid" data-rows={JSON.stringify(layout)}>
            {dragConfig?.enabled === true && (
                <button
                    onClick={({ nativeEvent }) => {
                        const next = layout.map((item) => ({ ...item, w: 32 }));
                        onResizeStart?.(layout, null, null, null, nativeEvent, null);
                        onResizeStop?.(next, null, null, null, nativeEvent, null);
                    }}
                >
                    Resize section
                </button>
            )}
            {dragConfig?.enabled === true && (
                <button
                    onClick={({ nativeEvent }) => {
                        const next = layout.map((item) => ({ ...item, y: item.y + 1 }));
                        onDragStart?.(layout, null, null, null, nativeEvent, null);
                        onDragStop?.(next, null, null, null, nativeEvent, null);
                    }}
                >
                    Move down
                </button>
            )}
            {children}
        </div>
    ),
}));
vi.mock("@mantine/charts", () => {
    const empty = () => null;
    return {
        AreaChart: empty,
        BarChart: empty,
        LineChart: empty,
        CompositeChart: empty,
        DonutChart: ({ className }: { className?: string }) => (
            <div data-testid="donut" className={className} />
        ),
    };
});
const key = "monori.dashboard.layout.v2.demo";
function dashboard(owner = "demo") {
    const results = computeRange(seed(), 2025, 2026);
    return <DashboardLayout firstYear={2025} lastYear={2026} results={results} owner={owner} />;
}
beforeEach(() => {
    vi.setSystemTime(new Date("2026-07-01T12:00:00"));
    resetStore();
    viewport.width = 1188;
    viewport.mounted = true;
});
afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});
function click(name: string) {
    fireEvent.click(screen.getByRole("button", { name }));
}

it("keeps unsaved edits when the reset dialog is cancelled", () => {
    renderUI(dashboard());
    click("Edit layout");
    fireEvent.click(screen.getAllByText("Resize section")[1]!);
    click("Reset layout");
    const dialog = screen.getByRole("dialog", { name: "Reset dashboard layout?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    click("Save");
    expect(localStorage.getItem(key)).toContain('"i":"year:income","x":0,"y":0,"w":16');
});

it("saves only built-in geometry, reconciles stale cards, and cancels a reset", () => {
    localStorage.setItem(key, JSON.stringify([{ i: "gone", x: 0, y: 0, w: 4, h: 2 }]));
    const { unmount } = renderUI(dashboard());
    click("Edit layout");
    expect(screen.queryByText("Add widget")).not.toBeInTheDocument();
    fireEvent.click(screen.getAllByText("Resize section")[1]!);
    click("Save");
    const saved = localStorage.getItem(key);
    expect(saved).toContain('"i":"year:income","x":0,"y":0,"w":16');
    expect(saved).toContain('"i":"metric:net"');
    expect(saved).not.toContain("gone");
    unmount();
    renderUI(dashboard());
    click("Edit layout");
    click("Reset layout");
    click("Yes, reset");
    click("Cancel");
    expect(localStorage.getItem(key)).toBe(saved);
    click("Edit layout");
    click("Reset layout");
    click("Yes, reset");
    click("Save");
    expect(localStorage.getItem(key)).toContain('"i":"year:income","x":0,"y":0,"w":12');
});
it("recovers from invalid storage and keeps a failed save editable", () => {
    localStorage.setItem(key, "broken");
    renderUI(dashboard());
    click("Edit layout");
    vi.spyOn(localStorage, "setItem").mockImplementation(() => {
        throw new Error("quota");
    });
    click("Save");
    expect(screen.getByRole("alert")).toHaveTextContent("Could not save");
    click("Cancel");
});
it("keeps the original read-only layout on small screens", () => {
    viewport.mounted = false;
    const view = dashboard();
    const { rerender } = renderUI(view);
    viewport.mounted = true;
    viewport.width = 380;
    rerender(dashboard());
    expect(screen.getByText("Dashboard")).toBeVisible();
    expect(screen.getByText("Yearly analytics")).toBeVisible();
    expect(screen.queryByLabelText("Edit layout")).not.toBeInTheDocument();
});
it("scales only overflowing numbers and releases the observer", () => {
    let update = () => {};
    const disconnect = vi.fn();
    vi.stubGlobal(
        "ResizeObserver",
        class {
            constructor(callback: () => void) {
                update = callback;
            }
            observe() {}
            disconnect = disconnect;
        },
    );
    const { unmount } = renderUI(
        <div className="dash-grid-card">
            <div className="kpi">
                <div>
                    <span ref={fitNumber}>123</span>
                </div>
            </div>
        </div>,
    );
    const number = screen.getByText("123");
    vi.spyOn(number, "offsetWidth", "get").mockReturnValue(120);
    const width = vi.spyOn(number.parentElement!, "clientWidth", "get").mockReturnValue(60);
    update();
    expect(number.style.transform).toBe("scale(0.5)");
    const write = vi.spyOn(number.style, "transform", "set");
    update();
    expect(write).not.toHaveBeenCalled();
    width.mockReturnValue(200);
    update();
    expect(number.style.transform).toBe("");
    unmount();
    expect(disconnect).toHaveBeenCalled();
});

it("uses a fluid donut inside the resizable dashboard", () => {
    const results = computeRange(
        seed({ transactions: [tx(1, { date: `${new Date().getFullYear()}-02-10` })] }),
        2025,
        2026,
    );
    renderUI(<DashboardLayout firstYear={2025} lastYear={2026} results={results} owner="demo" />);
    expect(screen.getAllByTestId("donut")[0]).toHaveClass("dash-grid-ring");
});

it.each([1, 2, 3, 4, 5])(
    "keeps integral spans and wraps %i accounts after four columns",
    (count) => {
        const accounts = Array.from({ length: count }, (_, i) => ({
            id: i + 1,
            name: `Account ${i + 1}`,
        }));
        const results = computeRange(seed({ accounts }), 2025, 2026);
        renderUI(
            <DashboardLayout firstYear={2025} lastYear={2026} results={results} owner="demo" />,
        );
        click("Edit layout");
        click("Save");
        const columns = Math.min(4, count);
        const expected = accounts.map(({ id }, index) => ({
            i: `account:${id}`,
            x: (index % columns) * (48 / columns),
            y: Math.floor(index / columns) * 2,
            w: 48 / columns,
            h: 2,
        }));
        expect(JSON.parse(localStorage.getItem(key)!)).toEqual(expect.arrayContaining(expected));
    },
);

it("snaps saved heights to the new pitch without rewriting the saved dimensions", () => {
    const saved = JSON.stringify([{ i: "metric:net", x: 0, y: 4, w: 12, h: 4 }]);
    localStorage.setItem(key, saved);
    const { rerender } = renderUI(dashboard());
    const check = (rows: number) =>
        expect(
            JSON.parse(screen.getAllByTestId("grid")[0]!.getAttribute("data-rows")!),
        ).toContainEqual(expect.objectContaining({ i: "metric:net", h: rows, y: rows }));
    check(9);
    viewport.width = 948;
    rerender(dashboard());
    check(11);
    click("Edit layout");
    fireEvent.click(screen.getAllByText("Resize section")[0]!);
    check(11);
    click("Cancel");
    expect(localStorage.getItem(key)).toBe(saved);
});

it("prevents a stale editor from overwriting a newer layout and reloads on cancel", () => {
    renderUI(dashboard());
    click("Edit layout");
    const newer = JSON.stringify([{ i: "year:income", x: 0, y: 0, w: 18, h: 2 }]);
    localStorage.setItem(key, newer);
    click("Save");
    expect(screen.getByRole("alert")).toHaveTextContent("another tab");
    expect(localStorage.getItem(key)).toBe(newer);
    click("Cancel");
    click("Edit layout");
    click("Save");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem(key)!)).toContainEqual(
        expect.objectContaining({ i: "year:income", w: 18 }),
    );
});
it("edits accounts added mid-draft without losing annual changes", () => {
    renderUI(dashboard());
    click("Edit layout");
    fireEvent.click(screen.getAllByText("Resize section")[1]!);
    act(() => {
        seed({ accounts: [{ id: 1 }, { id: 2 }] });
    });
    fireEvent.click(screen.getAllByText("Resize section")[0]!);
    click("Save");
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual(
        expect.arrayContaining([
            expect.objectContaining({ i: "account:2", w: 16 }),
            expect.objectContaining({ i: "year:income", w: 16 }),
        ]),
    );
});

const accountKey = "monori.dashboard.layout.v1.42";
const url = "/api/dashboard/layout?owner_id=42";
const card = { i: "year:income", x: 7.5, y: 0, w: 18.5, h: 2 };
const empty = { revision: 0, items: [] };
const remote = { revision: 3, items: [card] };
const edit = () => screen.getByRole("button", { name: "Edit layout" });
const annualRows = () => screen.getAllByTestId("grid")[1]!.getAttribute("data-rows");

it("imports browser geometry only for a new account and accepts a concurrent winner", async () => {
    const items = [{ ...card, w: 20 }];
    localStorage.setItem(accountKey, JSON.stringify(items));
    const fetch = vi
        .fn()
        .mockResolvedValueOnce(Response.json(empty))
        .mockResolvedValueOnce(new Response(null, { status: 409 }))
        .mockResolvedValueOnce(Response.json(remote));
    vi.stubGlobal("fetch", fetch);
    renderUI(dashboard("42"));
    expect(screen.getByRole("status", { name: "Loading" })).toBeVisible();
    await waitFor(() => expect(edit()).toBeEnabled());
    expect(fetch).toHaveBeenNthCalledWith(
        2,
        url,
        expect.objectContaining({ method: "PUT", body: JSON.stringify({ revision: 0, items }) }),
    );
    expect(annualRows()).toContain('"i":"year:income","x":15,"y":0,"w":37');
});

it("prefers the account layout, retains failed edits and saves both sections on retry", async () => {
    localStorage.setItem(accountKey, JSON.stringify([{ ...card, w: 20 }]));
    const fetch = vi
        .fn<typeof globalThis.fetch>()
        .mockResolvedValueOnce(Response.json(remote))
        .mockRejectedValueOnce(new Error("offline"))
        .mockResolvedValueOnce(Response.json({ revision: 4, items: [{ ...card, w: 16 }] }));
    vi.stubGlobal("fetch", fetch);
    renderUI(dashboard("42"));
    await waitFor(() => expect(edit()).toBeEnabled());
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(annualRows()).toContain('"i":"year:income","x":15,"y":0,"w":37');
    click("Edit layout");
    click("Load browser layout");
    expect(annualRows()).toContain('"i":"year:income","x":15,"y":0,"w":40');
    expect(fetch).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getAllByText("Resize section")[1]!);
    click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not save");
    click("Save");
    await waitFor(() => expect(edit()).toBeEnabled());
    const [path, request] = fetch.mock.calls[2]!;
    expect(path).toBe(url);
    expect(request?.method).toBe("PUT");
    expect(request?.body).toContain('"revision":3');
    expect(request?.body).toContain('"i":"metric:net"');
    expect(request?.body).toContain('"i":"year:income","x":7.5,"y":0,"w":16');
});

it("blocks edits after a failed read and reloads the winning layout on cancel", async () => {
    const fetch = vi
        .fn()
        .mockRejectedValueOnce(new Error("offline"))
        .mockResolvedValueOnce(Response.json(empty))
        .mockResolvedValueOnce(new Response(null, { status: 409 }))
        .mockResolvedValueOnce(Response.json(remote));
    vi.stubGlobal("fetch", fetch);
    localStorage.removeItem(accountKey);
    renderUI(dashboard("42"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
    expect(edit()).toBeDisabled();
    click("Retry");
    await waitFor(() => expect(edit()).toBeEnabled());
    click("Edit layout");
    click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("another device");
    click("Cancel");
    await waitFor(() => expect(edit()).toBeEnabled());
    expect(annualRows()).toContain('"i":"year:income","x":15,"y":0,"w":37');
});

it("asks for a reload instead of retrying a save under a different account", async () => {
    vi.stubGlobal(
        "fetch",
        vi
            .fn()
            .mockResolvedValueOnce(Response.json(remote))
            .mockResolvedValueOnce(new Response(null, { status: 403 })),
    );
    renderUI(dashboard("42"));
    await waitFor(() => expect(edit()).toBeEnabled());
    click("Edit layout");
    click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("Account changed. Reload");
    expect(screen.getByText("Cancel")).toBeEnabled();
});

it("preserves fractional horizontal geometry when dragging vertically", () => {
    localStorage.setItem(key, JSON.stringify([card]));
    renderUI(dashboard());
    click("Edit layout");
    fireEvent.click(screen.getAllByText("Move down")[1]!);
    click("Save");
    expect(JSON.parse(localStorage.getItem(key)!)).toContainEqual({ ...card, y: 25 / 55 });
});
