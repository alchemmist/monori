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
        expect(result.current.active).toBe(true);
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
    it("refreshes a deferred slot and reports a lost status without rearming it", async () => {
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
            .mockRejectedValue(new Error("private error"));
        renderUI(<SyncSchedule id={7} available disabled={false} />);
        await advance(0);
        const first = screen.getByRole("status").textContent;
        await advance(29999);
        expect(check).toHaveBeenCalledOnce();
        await advance(1);
        expect(screen.getByRole("status").textContent).not.toBe(first);
        await advance(30000);
        expect(screen.getByRole("alert")).toHaveTextContent("Could not check the retry");
        expect(screen.getByRole("button", { name: "Remove schedule" })).toBeEnabled();
        await advance(30000);
        expect(check).toHaveBeenCalledTimes(3);
    });
});
