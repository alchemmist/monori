import dayjs from "dayjs";
import type { ManualSyncPeriod, PeriodCalendar } from "../types.js";

export function tbankCalendar(now = new Date()): PeriodCalendar {
    const timezone = "Europe/Moscow";
    const today = new Intl.DateTimeFormat("sv-SE", { timeZone: timezone }).format(now);
    const day = dayjs(today);
    const month = day.startOf("month");
    const iso = "YYYY-MM-DD";
    return {
        timezone,
        today,
        last_7_days: day.subtract(6, "day").format(iso),
        last_30_days: day.subtract(29, "day").format(iso),
        this_month: month.format(iso),
        last_month: month.subtract(1, "month").format(iso),
        last_month_end: month.subtract(1, "day").format(iso),
        last_3_months: month.subtract(2, "month").format(iso),
        this_year: day.startOf("year").format(iso),
    };
}

type Range = Exclude<ManualSyncPeriod, { kind: "preset" }>;
type Choice = Extract<ManualSyncPeriod, { kind: "preset" }>["value"] | Range["kind"] | "standard";
export interface Selection {
    choice: Choice;
    draft?: string;
    start: string;
    end: string;
}
export const standard: Selection = { choice: "standard", start: "", end: "" };
export function validDay(value: string) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const day = new Date(value);
    return Number.isFinite(day.getTime()) && day.toISOString().startsWith(value);
}
export function selectedRange(
    calendar: PeriodCalendar | undefined,
    selection: Selection,
    archiveSync: boolean,
): Range | null | undefined {
    const { choice } = selection;
    if (choice === "standard") return undefined;
    if (!calendar) return null;
    if (choice === "all_available") return archiveSync ? { kind: choice } : null;
    if (choice === "incremental") return { kind: choice };
    const calendarBounds = () => {
        const explicit = choice === "custom" || choice === "next_gap";
        const start = explicit ? selection.start : calendar[choice];
        const end = explicit
            ? selection.end
            : choice === "last_month"
              ? calendar.last_month_end
              : calendar.today;

        return { start, end };
    };

    const { start, end } = calendarBounds();
    if (!validRange(start, end, calendar.today)) return null;
    return { kind: choice === "next_gap" ? choice : "custom", start, end };
}

// Invalid manual selections must never fall back to a bodyless request.
export function submission(range: ReturnType<typeof selectedRange>) {
    if (range === null) throw new Error("Invalid sync period");
    return range;
}

export function previewRequest(
    range: ReturnType<typeof selectedRange>,
    calendar: PeriodCalendar | undefined,
    refDirty: boolean,
) {
    if (refDirty || !calendar || (range?.kind !== "incremental" && range?.kind !== "next_gap"))
        return null;
    return { period: range, timezone: calendar.timezone };
}

function validRange(start: string, end: string, today: string) {
    if (!validDay(start) || !validDay(end) || start < "0001-01-01" || start > end || end > today)
        return false;

    return true;
}
