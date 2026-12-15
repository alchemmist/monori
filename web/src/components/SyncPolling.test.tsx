import { act, renderHook } from "@testing-library/react";
import { beforeEach, afterEach, describe, it, expect, vi } from "vitest";
import { api } from "../api.js";
import { renderUI, resetStore, screen } from "../test/render.jsx";
import { useStore } from "../store.js";
import { SyncSchedule } from "./SyncSchedule.jsx";
import { useSyncProgress } from "./useSyncProgress.js";

const advance = async (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("Background sync timers", () => {
    beforeEach(() => {
        resetStore();
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    });
    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
    });
    it("backs off after failed polls and stops on a terminal result", async () => {
        const run = {
            runId: "saved",
            stage: "running",
            sourceCount: 1,
            committedSources: 0,
            inserted: 0,
            skipped: 0,
        } as const;
        const poll = vi
            .spyOn(api, "syncProgress")
            .mockRejectedValueOnce(new Error("offline"))
            .mockResolvedValueOnce(run)
            .mockResolvedValueOnce({ ...run, stage: "completed", committedSources: 1 });
        const { result } = renderHook(() => useSyncProgress(7));
        await advance(0);
        expect(result.current.pollError).toContain("Retrying");
        await advance(1999);
        expect(poll).toHaveBeenCalledOnce();
        await advance(1);
        expect(result.current.activeRun?.connectionId).toBe(7);
        expect(result.current.pollError).toBe("");
        await advance(1000);
        expect(result.current.progress?.stage).toBe("completed");
        await advance(30000);
        expect(poll).toHaveBeenCalledTimes(3);
    });
    it("slows repeated and failed polls in a hidden tab", async () => {
        vi.spyOn(document, "hidden", "get").mockReturnValue(true);
        const poll = vi
            .spyOn(api, "syncProgress")
            .mockRejectedValueOnce(new Error("offline"))
            .mockResolvedValue({
                runId: "saved",
                stage: "awaiting_user",
                sourceCount: 1,
                committedSources: 0,
                inserted: 0,
                skipped: 0,
            });
        const { unmount } = renderHook(() => useSyncProgress(7));
        await advance(0);
        await advance(14999);
        expect(poll).toHaveBeenCalledOnce();
        await advance(1);
        await advance(14999);
        expect(poll).toHaveBeenCalledTimes(2);
        await advance(1);
        expect(poll).toHaveBeenCalledTimes(3);
        unmount();
        await advance(15000);
        expect(poll).toHaveBeenCalledTimes(3);
    });
    it("recovers a lost status by reading again without rearming the slot", async () => {
        const waiting = {
            hours: 6,
            timezone: "UTC",
            enabled: true,
            outcome: "retry_wait",
            nextAt: "2020-03-01T10:00:00Z",
        } as const;
        const check = vi
            .spyOn(api, "syncSchedule")
            .mockResolvedValueOnce(waiting)
            .mockResolvedValueOnce({ ...waiting, nextAt: "2020-03-01T10:05:00Z" })
            .mockRejectedValueOnce(new Error("private error"))
            .mockRejectedValueOnce(new Error("private error"))
            .mockResolvedValue(null);
        renderUI(<SyncSchedule id={7} available disabled={false} />);
        await advance(0);
        const first = screen.getByRole("status").textContent;
        await advance(29999);
        expect(check).toHaveBeenCalledOnce();
        await advance(1);
        expect(screen.getByRole("status").textContent).not.toBe(first);
        await advance(30000);
        expect(screen.getByRole("alert")).toHaveTextContent("Could not check automatic sync");
        expect(screen.getByRole("button", { name: "Remove schedule" })).toBeEnabled();
        await advance(29999);
        expect(check).toHaveBeenCalledTimes(3);
        await advance(1);
        expect(check).toHaveBeenCalledTimes(4);
        expect(screen.getByRole("alert")).toHaveTextContent("Retrying");
        await advance(30000);
        expect(check).toHaveBeenCalledTimes(5);
        expect(screen.queryByRole("alert")).toBeNull();
        expect(screen.getByRole("status")).toHaveTextContent("Automatic sync is off");
        await advance(60000);
        expect(check).toHaveBeenCalledTimes(5);
    });
    const running = {
        runId: "saved",
        stage: "running",
        sourceCount: 1,
        committedSources: 0,
        inserted: 0,
        skipped: 0,
    } as const;
    it.each(["running", "awaiting_user", "retry_wait"] as const)(
        "paces %s from the first scheduled read and resets the delay after recovery",
        async (stage) => {
            const delay = { running: 1000, awaiting_user: 5000, retry_wait: 30000 }[stage];
            const run = { ...running, stage };
            const poll = vi
                .spyOn(api, "syncProgress")
                .mockResolvedValueOnce(run)
                .mockRejectedValueOnce(new Error("offline"))
                .mockResolvedValue(run);
            const load = useStore.getState().load;
            const { result } = renderHook(() => useSyncProgress(7));
            await advance(0);
            expect(result.current.progress).toEqual({ ...run, connectionId: 7 });
            expect(result.current.activeRun !== undefined).toBe(stage !== "retry_wait");
            await advance(delay - 1);
            expect(poll).toHaveBeenCalledOnce();
            await advance(1);
            expect(result.current.pollError).toContain("Retrying");
            await advance(Math.min(30000, delay * 2));
            expect(result.current.pollError).toBe("");
            await advance(delay - 1);
            expect(poll).toHaveBeenCalledTimes(3);
            await advance(1);
            expect(poll).toHaveBeenCalledTimes(4);
            expect(load).toHaveBeenCalledTimes(stage === "running" ? 0 : 1);
        },
    );
    it("refreshes the saved view once per question or terminal transition, not every poll", async () => {
        const question = { ...running, stage: "awaiting_user" } as const;
        const poll = vi
            .spyOn(api, "syncProgress")
            .mockResolvedValueOnce(running)
            .mockResolvedValueOnce(question)
            .mockResolvedValueOnce(question)
            .mockResolvedValueOnce(running)
            .mockResolvedValue({ ...running, stage: "completed" });
        const load = useStore.getState().load;
        const { result } = renderHook(() => useSyncProgress(7));
        await advance(0);
        expect(load).not.toHaveBeenCalled();
        await advance(1000);
        expect(load).toHaveBeenCalledExactlyOnceWith({ preserveView: true });
        await advance(5000);
        await advance(5000);
        expect(result.current.progress?.stage).toBe("running");
        expect(load).toHaveBeenCalledOnce();
        await advance(1000);
        expect(result.current.activeRun).toBeUndefined();
        expect(load).toHaveBeenCalledTimes(2);
        await advance(60000);
        expect(poll).toHaveBeenCalledTimes(5);
    });
    it.each(["success", "error"])(
        "ignores a late %s after polling is suspended",
        async (outcome) => {
            let settle!: () => void;
            const poll = vi.spyOn(api, "syncProgress").mockImplementation(
                () =>
                    new Promise((resolve, reject) => {
                        settle = () =>
                            outcome === "success"
                                ? resolve({ ...running, stage: "completed" })
                                : reject(new Error("late"));
                    }),
            );
            const { result, rerender } = renderHook(
                ({ enabled }) => useSyncProgress(enabled ? 7 : null),
                { initialProps: { enabled: true } },
            );
            rerender({ enabled: false });
            await act(async () => settle());
            await advance(60000);
            expect(result.current.pollError).toBe("");
            expect(result.current.progress).toBeUndefined();
            expect(useStore.getState().load).not.toHaveBeenCalled();
            expect(poll).toHaveBeenCalledOnce();
        },
    );
    it("distinguishes no prior run from a tracked run disappearing", async () => {
        const poll = vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        const { result } = renderHook(() => useSyncProgress(7));
        await advance(0);
        await advance(60000);
        expect(poll).toHaveBeenCalledOnce();
        expect(result.current.pollError).toBe("");
        act(() => result.current.setProgress({ ...running, connectionId: 7 }));
        await advance(1000);
        expect(result.current.pollError).toContain("Sync changed");
        expect(result.current.progress).toEqual({ ...running, connectionId: 7 });
        await advance(60000);
        expect(poll).toHaveBeenCalledTimes(2);
    });
});
