import { describe, expect, it } from "vitest";
import {
    previewRequest,
    selectedRange,
    standard,
    submission,
    tbankCalendar,
} from "./syncPeriod.js";

const calendar = {
    today: "2024-03-06",
    timezone: "Europe/Moscow",
    last_7_days: "2024-02-29",
    last_30_days: "2024-02-06",
    this_month: "2024-03-01",
    last_month: "2024-02-01",
    last_month_end: "2024-02-29",
    last_3_months: "2024-01-01",
    this_year: "2024-01-01",
};

describe("sync period selection", () => {
    it("uses the Moscow date at midnight and includes leap day in February", () => {
        expect(tbankCalendar(new Date("2024-03-05T21:00:00Z"))).toEqual(calendar);
    });
    it("keeps standard sync available but rejects stale choices after capability loss", () => {
        expect(selectedRange(undefined, standard, false)).toBeUndefined();
        const archive = { ...standard, choice: "all_available" } as const;
        expect(selectedRange(undefined, archive, true)).toBeNull();
        expect(selectedRange(calendar, archive, false)).toBeNull();
        expect(selectedRange(calendar, archive, true)).toEqual({
            kind: "all_available",
        });
    });

    it.each([
        ["02024-03-01", "2024-03-06"],
        ["2024-03-01T00:00", "2024-03-06"],
        ["0001-01-01", "12024-03-01"],
        ["2024-03-01", "2024-03-05Z"],
        ["0000-12-31", "2024-03-06"],
        ["2024-03-05", "2024-03-04"],
        ["2024-03-01", "2024-03-07"],
    ])("rejects malformed or out-of-range dates %s through %s", (start, end) => {
        expect(selectedRange(calendar, { choice: "custom", start, end }, false)).toBeNull();
    });

    it.each(["0001-01-01", calendar.today])("includes the single boundary day %s", (day) => {
        const range = { start: day, end: day };
        expect(selectedRange(calendar, { choice: "next_gap", ...range }, false)).toEqual({
            kind: "next_gap",
            ...range,
        });
    });
});

it("uses the bank calendar for presets and only forwards custom dates for explicit ranges", () => {
    const dates = { start: "2024-02-01", end: "2024-02-08" };
    const choose = (choice: "custom" | "last_month" | "last_7_days" | "incremental") =>
        selectedRange(calendar, { choice, ...dates }, false);
    expect(choose("incremental")).toEqual({ kind: "incremental" });
    expect(choose("custom")).toEqual({ kind: "custom", ...dates });
    expect(choose("last_month")).toEqual({
        kind: "custom",
        start: "2024-02-01",
        end: "2024-02-29",
    });
    expect(choose("last_7_days")).toEqual({
        kind: "custom",
        start: "2024-02-29",
        end: "2024-03-06",
    });
});

describe("sync submission", () => {
    it("distinguishes a stale selection from deliberate standard sync", () => {
        expect(() => submission(null)).toThrow("Invalid sync period");
        expect(submission(undefined)).toBeUndefined();
        const archive = { kind: "all_available" } as const;
        expect(submission(archive)).toEqual(archive);
    });
    it("only previews verified refresh modes with a saved reference and calendar", () => {
        const incremental = { kind: "incremental" } as const;
        const gap = { kind: "next_gap", start: calendar.this_month, end: calendar.today } as const;
        for (const period of [incremental, gap]) {
            expect(previewRequest(period, calendar, false)).toEqual({
                period,
                timezone: calendar.timezone,
            });
            expect(previewRequest(period, calendar, true)).toBeNull();
            expect(previewRequest(period, undefined, false)).toBeNull();
        }
        expect(previewRequest(null, calendar, false)).toBeNull();
        expect(previewRequest(undefined, calendar, false)).toBeNull();
        expect(previewRequest({ ...gap, kind: "custom" }, calendar, false)).toBeNull();
        expect(previewRequest({ kind: "all_available" }, calendar, false)).toBeNull();
    });
});
