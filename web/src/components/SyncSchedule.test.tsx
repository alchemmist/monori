import { act, fireEvent } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { renderUI, screen } from "../test/render.jsx";
import { SyncSchedule } from "./SyncSchedule.jsx";

const waiting = {
    hours: 6,
    timezone: "UTC",
    enabled: true,
    outcome: "retry_wait",
    nextAt: "2024-01-01T10:00:00Z",
} as const;
const updated = { ...waiting, hours: 12, outcome: "scheduled" } as const;
const advance = async (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
const interval = () => screen.getByRole("button", { name: /Automatic sync interval/ });
async function choose(hours: number) {
    fireEvent.click(interval());
    await advance();
    fireEvent.click(screen.getByRole("option", { name: `Every ${hours} hours` }));
}
const remove = () => screen.getByRole("button", { name: "Remove schedule" });
const update = () => screen.getByRole("button", { name: "Update interval" });
const panel = (id = 7) => <SyncSchedule id={id} available disabled={false} />;

describe("Automatic sync consent and retries", () => {
    beforeEach(() => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
        vi.setSystemTime(new Date(waiting.nextAt));
    });
    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
    });
    it("retries an initial read error, but cancels the retry when closed", async () => {
        const check = vi
            .spyOn(api, "syncSchedule")
            .mockRejectedValueOnce(new Error("private"))
            .mockRejectedValueOnce(new Error("private"))
            .mockResolvedValue(updated);
        const first = renderUI(panel());
        await advance();
        expect(screen.getByRole("alert")).toHaveTextContent("Could not check automatic sync");
        first.unmount();
        renderUI(panel(8));
        await advance();
        await advance(29999);
        expect(check).toHaveBeenCalledTimes(2);
        await advance(1);
        expect(check.mock.calls).toEqual([[7], [8], [8]]);
        expect(screen.queryByRole("alert")).toBeNull();
        expect(interval()).toHaveTextContent("Every 12 hours");
    });
    it("cancels a failed status retry when the owner removes consent", async () => {
        const check = vi
            .spyOn(api, "syncSchedule")
            .mockResolvedValueOnce(waiting)
            .mockRejectedValue(new Error("private"));
        const revoke = vi.spyOn(api, "deleteSyncSchedule").mockResolvedValue();
        renderUI(panel());
        await advance();
        await advance(30000);
        expect(screen.getByRole("alert")).toHaveTextContent("Retrying");
        expect(interval()).toBeDisabled();
        fireEvent.click(remove());
        await advance();
        expect(screen.queryByRole("alert")).toBeNull();
        expect(screen.getByRole("status")).toHaveTextContent("Automatic sync is off");
        await advance(60000);
        expect(check).toHaveBeenCalledTimes(2);
        expect(revoke).toHaveBeenCalledExactlyOnceWith(7);
    });
    it.each([false, true])(
        "reflects an interval changed elsewhere unless edited locally (edited: %s)",
        async (edited) => {
            const check = vi
                .spyOn(api, "syncSchedule")
                .mockResolvedValueOnce(waiting)
                .mockResolvedValueOnce({ ...updated, nextAt: "2024-01-01T10:01:30Z" })
                .mockResolvedValueOnce({
                    ...updated,
                    enabled: false,
                    outcome: "running",
                    nextAt: null,
                })
                .mockResolvedValue(null);
            const save = vi.spyOn(api, "setSyncSchedule");
            renderUI(panel());
            await advance();
            expect(interval()).toHaveTextContent("Every 6 hours");
            expect(update()).toBeDisabled();
            await choose(24);
            if (!edited) await choose(6);
            await advance(30000);
            expect(screen.getByRole("status")).toHaveTextContent("Every 12 hours");
            expect(interval()).toHaveTextContent(edited ? "Every 24 hours" : "Every 12 hours");
            if (edited) expect(update()).toBeEnabled();
            else expect(update()).toBeDisabled();
            await advance(59999);
            expect(check).toHaveBeenCalledTimes(2);
            await advance(1);
            expect(check).toHaveBeenCalledTimes(3);
            expect(interval()).toBeDisabled();
            await advance(29999);
            expect(check).toHaveBeenCalledTimes(3);
            await advance(1);
            expect(check).toHaveBeenCalledTimes(4);
            expect(screen.getByRole("status")).toHaveTextContent("Automatic sync is off");
            await advance(60000);
            expect(check).toHaveBeenCalledTimes(4);
            expect(save).not.toHaveBeenCalled();
        },
    );
    it("only accepts supported intervals and waits for confirmation before re-enabling edits", async () => {
        vi.spyOn(api, "syncSchedule").mockResolvedValue(null);
        let confirm!: () => void;
        const save = vi.spyOn(api, "setSyncSchedule").mockImplementation(
            () =>
                new Promise((resolve) => {
                    confirm = () => resolve(updated);
                }),
        );
        renderUI(panel());
        await advance();
        expect(interval()).toHaveTextContent("Every 24 hours");
        expect(screen.queryByText("Remove schedule")).toBeNull();
        await choose(12);

        const enable = screen.getByRole("button", { name: "Enable schedule" });
        fireEvent.click(enable);
        expect(save).toHaveBeenCalledExactlyOnceWith(7, 12);
        expect(interval()).toBeDisabled();
        expect(enable).toBeDisabled();
        await act(async () => confirm());
        expect(update()).toBeDisabled();
        expect(interval()).toBeEnabled();
        await choose(6);
        expect(interval()).toHaveTextContent("Every 6 hours");
        expect(update()).toBeEnabled();
        vi.spyOn(api, "deleteSyncSchedule").mockResolvedValue();
        fireEvent.click(remove());
        await advance();
        expect(interval()).toHaveTextContent("Every 24 hours");
    });
    it("locks edits while a scheduled pull is active but still allows revocation", async () => {
        vi.spyOn(api, "syncSchedule").mockResolvedValue({
            ...waiting,
            enabled: false,
            outcome: "running",
            nextAt: null,
        });
        const revoke = vi.spyOn(api, "deleteSyncSchedule").mockResolvedValue();
        renderUI(panel());
        await advance();
        expect(interval()).toBeDisabled();
        expect(screen.getByText("Enable schedule").closest("button")).toBeDisabled();
        expect(remove()).toBeEnabled();
        fireEvent.click(remove());
        await advance();
        expect(revoke).toHaveBeenCalledWith(7);
        expect(interval()).toHaveTextContent("Every 24 hours");
        expect(screen.queryByText("Remove schedule")).toBeNull();
    });
    it.each(["success", "failure"])(
        "ignores a late initial %s for the previous connection",
        async (outcome) => {
            let settle!: () => void;
            vi.spyOn(api, "syncSchedule")
                .mockImplementationOnce(
                    () =>
                        new Promise((resolve, reject) => {
                            settle = () =>
                                outcome === "success"
                                    ? resolve(waiting)
                                    : reject(new Error("private"));
                        }),
                )
                .mockResolvedValue(updated);
            const { rerender } = renderUI(panel());
            rerender(panel(8));
            await advance();
            await act(async () => settle());
            expect(screen.queryByRole("alert")).toBeNull();
            expect(screen.getByRole("status")).toHaveTextContent("Every 12 hours");
            expect(interval()).toHaveTextContent("Every 12 hours");
        },
    );
    it.each(["success", "failure"])(
        "ignores a late retry %s after consent was revoked",
        async (outcome) => {
            let settle!: () => void;
            const check = vi
                .spyOn(api, "syncSchedule")
                .mockResolvedValueOnce(waiting)
                .mockImplementationOnce(
                    () =>
                        new Promise((resolve, reject) => {
                            settle = () =>
                                outcome === "success"
                                    ? resolve(updated)
                                    : reject(new Error("private"));
                        }),
                );
            vi.spyOn(api, "deleteSyncSchedule").mockResolvedValue();
            renderUI(panel());
            await advance();
            await advance(30000);
            fireEvent.click(remove());
            await advance();
            await act(async () => settle());
            expect(screen.getByRole("status")).toHaveTextContent("Automatic sync is off");
            expect(screen.queryByRole("alert")).toBeNull();
            expect(check).toHaveBeenCalledTimes(2);
        },
    );
    it("cancels the retry timer on unmount and never polls a suspended retry", async () => {
        const check = vi
            .spyOn(api, "syncSchedule")
            .mockResolvedValueOnce(waiting)
            .mockResolvedValue({ ...waiting, enabled: false, nextAt: null });
        const first = renderUI(panel());
        await advance();
        first.unmount();
        renderUI(panel(8));
        await advance();
        await advance(90000);
        expect(check).toHaveBeenCalledTimes(2);
        expect(screen.getByRole("status")).toHaveTextContent("Automatic retry is paused");
    });
    it("does not retry while removal is unconfirmed or expose provider errors", async () => {
        let fail!: () => void;
        const check = vi.spyOn(api, "syncSchedule").mockResolvedValue(waiting);
        vi.spyOn(api, "deleteSyncSchedule")
            .mockImplementationOnce(
                () =>
                    new Promise((_, reject) => {
                        fail = () => reject(new Error("private"));
                    }),
            )
            .mockResolvedValue();
        renderUI(panel());
        await advance();
        fireEvent.click(remove());
        expect(remove()).toBeDisabled();
        await advance(30000);
        expect(check).toHaveBeenCalledOnce();
        await act(async () => fail());
        expect(screen.getByRole("alert")).toHaveTextContent("Removal not confirmed");
        expect(screen.queryByText(/private/)).toBeNull();
        expect(interval()).toBeDisabled();
        expect(remove()).toBeEnabled();
        fireEvent.click(remove());
        await advance();
        expect(screen.queryByRole("alert")).toBeNull();
        expect(screen.getByRole("status")).toHaveTextContent("Automatic sync is off");
    });
});
