import { expect, it, vi } from "vitest";
import { renderUI, screen } from "../test/render.jsx";
import { SyncPeriodPicker } from "./SyncPeriodPicker.jsx";
import { tbankCalendar } from "./syncPeriod.js";

vi.mock("./TransactionDateFilter.jsx", () => ({
    TransactionCalendar: ({ value }: { value: [string | null, string | null] }) => (
        <output>{JSON.stringify(value)}</output>
    ),
}));
const calendar = tbankCalendar(new Date("2026-03-20T12:00:00Z"));
function picker(start: string, end: string, longHistory = false) {
    return renderUI(
        <SyncPeriodPicker
            calendar={calendar}
            selection={{ choice: "custom", start, end }}
            onChange={vi.fn()}
            disabled={false}
            archiveSync={false}
            verifiedRefresh={false}
            longHistory={longHistory}
        />,
    );
}
it.each([
    ["2026-03-10", "", '["2026-03-10",null]'],
    ["2026-03-10", "2026-03-01", "[null,null]"],
    ["2026-03-10", "2026-03-19", '["2026-03-10","2026-03-19"]'],
] as const)("shows the calendar bounds for %s through %s", async (start, end, expected) => {
    const { user, container } = picker(start, end);
    if (!end) expect(container.querySelector(".tx-edit__hint")).toHaveTextContent(/10.03.2026\s+—/);
    await user.click(screen.getByRole("button", { name: "Open calendar" }));
    expect(await screen.findByText(expected)).toBeInTheDocument();
});
it.each([
    ["2000-01-01", calendar.today, true, true],
    ["2000-01-01", calendar.today, false, false],
    ["2000-01-01", "2026-03-15", true, false],
    ["2026-01-01", calendar.today, true, false],
] as const)(
    "warns only for all-time fallback: %s to %s, long history: %s",
    (start, end, longHistory, warn) => {
        picker(start, end, longHistory);
        expect(
            screen.getByText(warn ? /only part of its history/ : /Inclusive · Europe\/Moscow/),
        ).toBeInTheDocument();
    },
);
