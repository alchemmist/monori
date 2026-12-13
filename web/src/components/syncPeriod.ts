import type { ManualSyncPeriod, PeriodCalendar } from "../types.js";
type Range = Extract<ManualSyncPeriod, { kind: "custom" }>;
export type Choice = Extract<ManualSyncPeriod, { kind: "preset" }>["value"] | "custom" | "standard";
export interface Selection {
    choice: Choice;
    start: string;
    end: string;
}
export const standard: Selection = { choice: "standard", start: "", end: "" };
export function selectedRange(
    calendar: PeriodCalendar | undefined,
    selection: Selection,
): Range | null | undefined {
    const { choice } = selection;
    if (choice === "standard") return undefined;
    if (!calendar) return null;
    const start = choice === "custom" ? selection.start : calendar[choice];
    const end =
        choice === "custom"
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
    return { kind: "custom", start, end };
}
