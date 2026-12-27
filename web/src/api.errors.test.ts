import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiConflict, api } from "./api.js";

const fetch = vi.fn();
beforeEach(() => {
    vi.stubGlobal("fetch", fetch.mockReset());
});
afterEach(() => {
    vi.unstubAllGlobals();
});

describe("error detail reporting", () => {
    const failure = (status: number, body: unknown, url = "/api/announcements") => ({
        ok: false,
        status,
        statusText: "Why",
        url,
        json: vi.fn().mockResolvedValue(body),
    });

    it("turns 409 conflicts into ApiConflict carrying the server detail", async () => {
        fetch.mockResolvedValueOnce(failure(409, { detail: "cards on the table" }));
        const error = await api.announcements("session").catch((e: unknown) => e);
        expect(error).toBeInstanceOf(ApiConflict);
        expect(String(error)).toContain("cards on the table");
    });

    it("keeps the baseline guidance when the conflict payload is structured", async () => {
        fetch.mockResolvedValueOnce(
            failure(409, { detail: { reason: "missing_baseline", accountIds: [1, 3] } }),
        );
        const error = await api.announcements("session").catch((e: unknown) => e);
        expect(error).toBeInstanceOf(ApiConflict);
        expect(String(error)).toMatch(/No verified baseline for #1, #3\. Choose/);
    });

    it("reports missing baselines verbatim on non-conflict failures too", async () => {
        fetch.mockResolvedValueOnce(
            failure(422, { detail: { reason: "missing_baseline", accountIds: [7] } }),
        );
        const error = await api.announcements("session").catch((e: unknown) => e);
        expect(error).not.toBeInstanceOf(ApiConflict);
        expect(String(error)).toMatch(/No verified baseline for #7/);
    });

    it("does not promote other failures to ApiConflict", async () => {
        fetch.mockResolvedValueOnce(failure(422, { detail: "not a conflict" }));
        const error = await api.announcements("session").catch((e: unknown) => e);
        expect(error).toBeInstanceOf(Error);
        expect(error).not.toBeInstanceOf(ApiConflict);
    });

    it("falls back to the status line when the body is unreadable", async () => {
        fetch.mockResolvedValueOnce({
            ok: false,
            status: 502,
            statusText: "Bad Gateway",
            url: "/api/announcements",
            json: vi.fn().mockRejectedValue(new Error("nope")),
        });
        await expect(api.announcements("session")).rejects.toThrow("502 Bad Gateway");
    });

    it("ignores non-string detail fields instead of stringifying them", async () => {
        fetch.mockResolvedValueOnce(failure(409, { detail: 3 }));
        const error = await api.announcements("session").catch((e: unknown) => e);
        expect(String(error)).toContain("409 Why");
        expect(error).toBeInstanceOf(ApiConflict);
    });
});
