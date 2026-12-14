import type { ManualSyncPeriod, PeriodCalendar } from "../types.js";
type Range = Exclude<ManualSyncPeriod, { kind: "preset" }>;
export type Choice =
    Extract<ManualSyncPeriod, { kind: "preset" }>["value"] | Range["kind"] | "standard";
export interface Selection {
    choice: Choice;
    start: string;
    end: string;
}
export const standard: Selection = { choice: "standard", start: "", end: "" };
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
    const explicit = choice === "custom" || choice === "next_gap";
    const start = explicit ? selection.start : calendar[choice];
    const end = explicit
        ? selection.end
        : choice === "last_month"
          ? calendar.last_month_end
          : calendar.today;
    if (
        !/^\d{4}-\d{2}-\d{2}$/.test(start) ||
        !/^\d{4}-\d{2}-\d{2}$/.test(end) ||
        start < "0001-01-01" ||
        start > end ||
        end > calendar.today
    )
        return null;
    return { kind: choice === "next_gap" ? choice : "custom", start, end };
}
