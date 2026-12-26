import { notifications } from "@mantine/notifications";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { readPendingAnnouncement } from "./AnnouncementComposer.js";
import AdminPage from "./AdminPage.jsx";
import { api } from "../api.js";
import { act } from "@testing-library/react";
import { fireEvent, renderUI, resetStore, screen, waitFor, within } from "../test/render.jsx";
import { useStore } from "../store.js";

// ru-RU grouping and the "₽" currency both use a non-breaking space (U+00A0)
const NBSP = "\u00a0";

const overview = {
    totals: { users: 2, transactions: 1234, accounts: 3, connections: 1 },
    newUsers30d: 1,
    activeUsers7d: 1,
    newUsers7d: 1,
    dbSizeBytes: 1536,
    registrations: [{ month: "2026-01", count: 1 }],
};
const user = {
    id: 7,
    email: "person@example.test",
    isAdmin: false,
    createdAt: "2026-01-01T12:00:00",
    lastLogin: "2026-02-03T12:30:00",
    accounts: 2,
    transactions: 12,
    lastTransaction: "2026-02-01",
    budgets: 3,
    connection: { status: "connected", lastSync: "2026-02-04", lastError: null },
};
const activity = {
    daily: [{ day: "2026-02-01", count: 4 }],
    features: [{ feature: "sync", count: 2 }],
    recentLogins: [{ email: user.email, at: "2026-02-03T12:30:00" }],
};
const detail = {
    user,
    accounts: [{ id: 1, name: "Card", transactions: 4, balance: 12345 }],
    featureUsage: [{ feature: "sync", count: 2 }],
    recentLogins: ["2026-02-03T12:30:00"],
    recentTransactions: [
        { id: 1, date: "2026-02-02", description: "Coffee", account: "Card", amount: -350 },
    ],
};
const adminTx = (id: number) => ({ ...detail.recentTransactions[0]!, id });

describe("AdminPage", () => {
    beforeEach(() => {
        sessionStorage.clear();
        resetStore();
        useStore.setState({ adminTick: 0, tabs: [] });
        vi.spyOn(api, "adminOverview").mockResolvedValue(overview);
        vi.spyOn(api, "adminUsers").mockResolvedValue([user]);
        vi.spyOn(api, "adminActivity").mockResolvedValue(activity);
    });
    afterEach(() => vi.restoreAllMocks());

    // the email also shows up in the recent-logins list, so the table row must
    // be located via its table cell rather than a bare text match
    const findUserRow = async (email = "person@example.test") =>
        (await screen.findByRole("cell", { name: email })).closest<HTMLElement>("tr")!;

    it("keeps a closed draft but refuses to send it under a replacement session", async () => {
        const publish = vi.spyOn(api, "publishAnnouncement");
        const notice = vi.spyOn(notifications, "show");
        const { user: events } = renderUI(<AdminPage />);
        const launch = await screen.findByRole("button", { name: "New notification" });
        expect(screen.queryByRole("dialog")).toBeNull();
        await events.click(launch);
        const dialog = within(await screen.findByRole("dialog"));
        await events.type(dialog.getByLabelText("Title"), "Update");
        await events.type(dialog.getByLabelText("Message"), "Release details");
        await events.click(dialog.getByRole("button", { name: "Preview" }));
        await events.keyboard("{Escape}");
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        await events.click(launch);
        const reopened = within(await screen.findByRole("dialog"));
        expect(reopened.getByText("Release details")).toBeVisible();
        try {
            localStorage.setItem("monori_token", "replacement");
            await events.click(reopened.getByRole("button", { name: "Send to everyone" }));
            expect(publish).not.toHaveBeenCalled();
            expect(notice).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Session changed. Reload before sending." }),
            );
            await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        } finally {
            localStorage.removeItem("monori_token");
        }
    });

    it("previews a broadcast and retries the same delivery after a failed response", async () => {
        const publish = vi
            .spyOn(api, "publishAnnouncement")
            .mockRejectedValueOnce(new Error("Offline"))
            .mockResolvedValue({ recipients: 1 });
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await screen.findByRole("button", { name: "New notification" }));
        const dialog = within(await screen.findByRole("dialog", { name: "New notification" }));
        const preview = dialog.getByRole("button", { name: "Preview" });
        expect(preview).toBeDisabled();
        await events.type(dialog.getByLabelText("Title"), " ");
        await events.type(dialog.getByLabelText("Message"), " ");
        expect(preview).toBeDisabled();
        await events.type(dialog.getByLabelText("Message"), "test");
        expect(preview).toBeDisabled();
        await events.clear(dialog.getByLabelText("Message"));
        await events.type(dialog.getByLabelText("Title"), " Release ");
        await events.type(dialog.getByLabelText("Message"), " ");
        expect(preview).toBeDisabled();
        await events.type(dialog.getByLabelText("Message"), "Try rules ");
        await events.click(preview);
        expect(screen.getByRole("dialog", { name: "Review notification" })).toBeVisible();
        expect(publish).not.toHaveBeenCalled();
        await events.click(dialog.getByRole("button", { name: "Send to everyone" }));
        await dialog.findByRole("button", { name: "Retry" });
        expect(dialog.getByRole("alert")).toBeVisible();
        await events.click(dialog.getByRole("button", { name: "Edit" }));
        await events.click(dialog.getByRole("button", { name: "Preview" }));
        await events.click(dialog.getByRole("button", { name: "Retry" }));
        expect(publish).toHaveBeenCalledTimes(2);
        expect(publish.mock.calls[0]?.[0]).toMatchObject({
            title: "Release",
            message: "Try rules",
        });
        expect(publish.mock.calls[0]?.[0].id).toBeTruthy();
        expect(publish.mock.calls[1]).toEqual(publish.mock.calls[0]);
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        await events.click(screen.getByRole("button", { name: "New notification" }));
        const next = within(await screen.findByRole("dialog"));
        await events.type(next.getByLabelText("Title"), "Release");
        await events.type(next.getByLabelText("Message"), "Try rules");
        await events.click(next.getByText("Preview"));
        expect(next.getByText("Send to everyone")).toBeVisible();
    });

    it("locks a pending send and clears a successful draft before the next broadcast", async () => {
        let complete!: (v: { recipients: number }) => void;
        const publish = vi.spyOn(api, "publishAnnouncement").mockReturnValue(
            new Promise((resolve) => {
                complete = resolve;
            }),
        );
        const delivered = vi.fn();
        window.addEventListener("monori:announcements", delivered);
        const { user: events } = renderUI(<AdminPage />);
        try {
            const launch = await screen.findByRole("button", { name: "New notification" });
            await events.click(launch);
            const dialog = within(await screen.findByRole("dialog"));
            await events.type(dialog.getByLabelText("Title"), "Feature");
            await events.type(dialog.getByLabelText("Message"), "Text");
            await events.click(dialog.getByRole("button", { name: "Preview" }));
            expect(dialog.queryByRole("alert")).toBeNull();
            await events.click(dialog.getByRole("button", { name: "Send to everyone" }));
            expect(dialog.getByRole("button", { name: "Edit" })).toBeDisabled();
            await events.keyboard("{Escape}");
            expect(screen.getByRole("dialog")).toBeVisible();
            await act(async () => complete({ recipients: 2 }));
            await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
            expect(await screen.findByText("Delivered to 2 users.")).toBeVisible();
            expect(delivered).toHaveBeenCalledOnce();
            expect(publish).toHaveBeenCalledOnce();
            await events.click(launch);
            expect(await screen.findByLabelText("Title")).toHaveValue("");
            expect(screen.getByLabelText("Message")).toHaveValue("");
        } finally {
            window.removeEventListener("monori:announcements", delivered);
        }
    });
    it("treats a corrupt pending announcement as absent", () => {
        sessionStorage.setItem("broken", "invalid");
        expect(readPendingAnnouncement("broken")).toBeNull();
    });

    it("recovers an unconfirmed broadcast after a remount until delivery is confirmed", async () => {
        const publish = vi
            .spyOn(api, "publishAnnouncement")
            .mockRejectedValueOnce(new Error("Lost response"))
            .mockResolvedValue({ recipients: 2 });
        useStore.setState({ user: { id: 42, email: "admin@example.com" } });
        const first = renderUI(<AdminPage />);
        await first.user.click(await screen.findByRole("button", { name: "New notification" }));
        const editor = within(await screen.findByRole("dialog"));
        await first.user.type(editor.getByLabelText("Title"), "Release");
        await first.user.type(editor.getByLabelText("Message"), "New reports");
        await first.user.click(editor.getByText("Preview"));
        await first.user.click(editor.getByText("Send to everyone"));
        await editor.findByRole("alert");
        expect(readPendingAnnouncement("monori:pending-announcement:42")).toEqual(
            publish.mock.calls[0]?.[0],
        );
        first.unmount();
        const second = renderUI(<AdminPage />);
        await second.user.click(await screen.findByRole("button", { name: "New notification" }));
        const restored = within(await screen.findByRole("dialog"));
        expect(restored.getByText("New reports")).toBeVisible();
        await second.user.click(restored.getByText("Edit"));
        expect(restored.getByLabelText("Title")).toHaveValue("Release");
        expect(restored.getByLabelText("Message")).toHaveValue("New reports");
        await second.user.click(restored.getByText("Preview"));
        await second.user.click(restored.getByText("Retry"));
        expect(publish.mock.calls[1]).toEqual(publish.mock.calls[0]);
        expect(
            Object.keys(sessionStorage).filter((key) =>
                key.startsWith("monori:pending-announcement:"),
            ),
        ).toHaveLength(0);
    });
    it("does not send if the tab cannot retain an idempotency key", async () => {
        const publish = vi.spyOn(api, "publishAnnouncement");
        const notice = vi.spyOn(notifications, "show");
        vi.spyOn(window, "sessionStorage", "get").mockImplementation(() => {
            throw new Error("Unavailable");
        });
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await screen.findByRole("button", { name: "New notification" }));
        const editor = within(await screen.findByRole("dialog"));
        await events.type(editor.getByLabelText("Title"), "Title");
        await events.type(editor.getByLabelText("Message"), "Text");
        await events.click(editor.getByText("Preview"));
        await events.click(editor.getByText("Send to everyone"));
        expect(publish).not.toHaveBeenCalled();
        expect(notice).toHaveBeenCalledWith(
            expect.objectContaining({ title: "Enable tab storage before sending a notification." }),
        );
    });
    it("creates a fresh id for a changed message and ignores late success after logout", async () => {
        const confirm = vi
            .spyOn(window, "confirm")
            .mockReturnValueOnce(false)
            .mockReturnValueOnce(true);
        const publish = vi
            .spyOn(api, "publishAnnouncement")
            .mockRejectedValueOnce(new Error("Offline"))
            .mockImplementationOnce(async () => {
                localStorage.setItem("monori_token", "next");
                return { recipients: 3 };
            });
        const { user: events } = renderUI(<AdminPage />);
        try {
            await events.click(await screen.findByRole("button", { name: "New notification" }));
            const dialog = within(await screen.findByRole("dialog"));
            await events.type(dialog.getByLabelText("Title"), "Release");
            await events.type(dialog.getByLabelText("Message"), "Old");
            await events.click(dialog.getByText("Preview"));
            await events.click(dialog.getByText("Send to everyone"));
            await dialog.findByRole("alert");
            await events.click(dialog.getByText("Edit"));
            await events.clear(dialog.getByLabelText("Message"));
            await events.type(dialog.getByLabelText("Message"), "New");
            await events.click(dialog.getByText("Preview"));
            expect(dialog.queryByRole("alert")).toBeNull();
            await events.click(dialog.getByText("Send to everyone"));
            expect(confirm).toHaveBeenCalledOnce();
            expect(publish).toHaveBeenCalledOnce();
            await events.click(dialog.getByText("Send to everyone"));
            expect(confirm).toHaveBeenCalledTimes(2);
            expect(publish.mock.calls[1]?.[0].id).not.toEqual(publish.mock.calls[0]?.[0].id);
            await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
            expect(screen.queryByText("Delivered to 3 users.")).toBeNull();
        } finally {
            localStorage.removeItem("monori_token");
        }
    });
    it("orders recent nonempty periods first and labels empty usage", async () => {
        vi.mocked(api.adminActivity).mockResolvedValue({
            ...activity,
            daily: [
                { day: "Jan", count: 2 },
                { day: "Feb", count: 3 },
            ],
            features: [{ feature: "unused", count: 0 }],
        });
        vi.mocked(api.adminOverview).mockResolvedValue({
            ...overview,
            registrations: [
                { month: "March", count: 1 },
                { month: "April", count: 4 },
            ],
        });
        const { user: events } = renderUI(<AdminPage />);
        const summary = await screen.findByText("Activity breakdown");
        await events.click(summary);
        const stats = within(summary.closest("details")!);
        expect(stats.getAllByRole("listitem").map((el) => el.textContent)).toEqual([
            "April4",
            "March1",
            "Feb3",
            "Jan2",
            "No activity yet",
        ]);
    });
    it("highlights only the active user and hides filtered details", async () => {
        vi.mocked(api.adminUsers).mockResolvedValue([
            user,
            { ...user, id: 8, email: "other@example.test" },
        ]);
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        const { user: events } = renderUI(<AdminPage />);
        const row = await findUserRow();
        expect(row).not.toHaveClass("admin-row_open");
        await events.click(row);
        expect(await screen.findByText("Coffee")).toBeVisible();
        expect(row).toHaveClass("admin-row_open");
        expect(await findUserRow("other@example.test")).not.toHaveClass("admin-row_open");
        await events.type(screen.getByRole("searchbox"), "other");
        expect(screen.queryByText("Coffee")).toBeNull();
    });
    it("filters the users table without changing the overview or activity", async () => {
        const { user: events } = renderUI(<AdminPage />);
        const input = await screen.findByRole("searchbox", { name: "Search users by email" });
        await events.type(input, "missing");
        expect(screen.getByText("No matching users")).toBeVisible();
        expect(screen.getByText("1.5 KB")).toBeVisible();
        await events.clear(input);
        await events.type(input, " PERSON ");
        expect(screen.queryByText("No matching users")).toBeNull();
        expect(await findUserRow()).toBeVisible();
        const summary = screen.getByText("Activity breakdown");
        expect(summary.closest("details")).not.toHaveAttribute("open");
        await events.click(summary);
        expect(within(summary.closest("details")!).getByText("2026-02-01")).toBeVisible();
    });

    it("loads the dashboard, opens SQL and shows a user detail", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        const { user: events } = renderUI(<AdminPage />);
        await screen.findByRole("heading", { name: "Admin" });
        expect(screen.getByText("1.5 KB")).toBeInTheDocument();
        expect(screen.getAllByText("person@example.test")).toHaveLength(2);
        await events.click(screen.getByRole("button", { name: "SQL console" }));
        expect(useStore.getState().tabs).toEqual([expect.objectContaining({ kind: "admin-sql" })]);
        await events.click(await findUserRow());
        await screen.findByText("Recent transactions");
        expect(screen.getByText("Coffee")).toBeInTheDocument();
        await events.click(screen.getByRole("button", { name: "Manage" }));
        expect(useStore.getState().tabs).toEqual(
            expect.arrayContaining([expect.objectContaining({ kind: "admin-tx" })]),
        );
    });

    it.each([true, false])(
        "drops deletion results after a session change (failure: %s)",
        async (fail) => {
            const show = vi.spyOn(notifications, "show");

            const request = vi.spyOn(api, "adminDeleteUser").mockImplementation(() => {
                localStorage.setItem("monori_token", "replacement");
                return fail ? Promise.reject(new Error("expired")) : Promise.resolve({});
            });
            const { user } = renderUI(<AdminPage />);
            await user.click(await screen.findByRole("button", { name: "Delete" }));
            await user.click(screen.getByRole("button", { name: "Sure?" }));
            expect(request).toHaveBeenCalledOnce();
            expect(show).not.toHaveBeenCalled();
            expect(screen.getByRole("button", { name: "Delete" })).toBeEnabled();
            expect(api.adminOverview).toHaveBeenCalledTimes(1);
        },
    );
    it("reports a deletion failure to the original session and enables retry", async () => {
        vi.spyOn(api, "adminDeleteUser").mockRejectedValue(new Error("expired"));
        const { user } = renderUI(<AdminPage />);
        await user.click(await screen.findByRole("button", { name: "Delete" }));
        await user.click(screen.getByRole("button", { name: "Sure?" }));
        expect(await screen.findByText("Delete failed")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Delete" })).not.toHaveAttribute("data-loading");
    });
    it("requires a second delete click and reloads the user table", async () => {
        vi.spyOn(api, "adminDeleteUser").mockResolvedValue({});
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await findUserRow());
        await screen.findByText("Coffee");
        const remove = screen.getByRole("button", { name: "Delete" });
        // the button starts idle (busy=false): not in Mantine's loading state
        expect(remove).not.toHaveAttribute("data-loading");
        await events.click(remove);
        expect(screen.getByRole("button", { name: "Sure?" })).toBeInTheDocument();
        expect(api.adminDeleteUser).not.toHaveBeenCalled();
        await events.click(screen.getByRole("button", { name: "Sure?" }));
        await waitFor(() => expect(api.adminDeleteUser).toHaveBeenCalledExactlyOnceWith(7));
        expect(await screen.findByText("User deleted")).toBeInTheDocument();
        expect(api.adminOverview).toHaveBeenCalledTimes(2);
        expect(screen.queryByText("Coffee")).toBeNull();
    });

    it("renders an API failure instead of an empty page", async () => {
        vi.mocked(api.adminOverview).mockRejectedValueOnce(new Error("forbidden"));
        renderUI(<AdminPage />);
        expect(
            await screen.findByText("Failed to load admin data: Error: forbidden"),
        ).toBeInTheDocument();
    });

    it("renders empty user data, admin and failed sync states", async () => {
        vi.spyOn(api, "adminUsers").mockResolvedValue([
            { ...user, id: 8, email: "admin@example.test", isAdmin: true, connection: null },
            {
                ...user,
                id: 9,
                email: "failed-sync@example.test",
                connection: { status: "error", lastSync: null, lastError: "token expired" },
            },
        ]);
        vi.spyOn(api, "adminActivity").mockResolvedValue({ ...activity, recentLogins: [] });
        vi.spyOn(api, "adminUserDetail").mockResolvedValue({
            user: { ...user, id: 8, email: "admin@example.test" },
            accounts: [],
            featureUsage: [],
            recentLogins: [],
            recentTransactions: [],
        });
        const { user: events } = renderUI(<AdminPage />);
        await screen.findByText("No logins yet");
        // only the isAdmin user carries the "admin" badge; the other two do not
        expect(screen.getAllByText("admin")).toHaveLength(1);
        expect(
            screen
                .getByText("failed-sync@example.test")
                .closest<HTMLElement>("tr")!
                .querySelector<HTMLElement>(".admin-sync")!,
        ).toHaveAttribute("title", "token expired");
        expect(screen.getAllByRole("button", { name: "Delete" })).toHaveLength(1);
        // the delete action sits on the non-admin row, and the admin row has none
        const adminRow = screen.getByText("admin@example.test").closest<HTMLElement>("tr")!;
        const nonAdminRow = screen
            .getByText("failed-sync@example.test")
            .closest<HTMLElement>("tr")!;
        expect(within(adminRow).queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
        expect(within(nonAdminRow).getByRole("button", { name: "Delete" })).toBeInTheDocument();

        await events.click(screen.getByText("admin@example.test"));
        expect(await screen.findByText("No accounts")).toBeInTheDocument();
        expect(screen.getByText("No API activity")).toBeInTheDocument();
        expect(screen.getByText("Never logged in")).toBeInTheDocument();
        expect(screen.getByText("No transactions")).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Full" })).not.toBeInTheDocument();
    });

    it("renders every KPI with its exact value and subtitle", async () => {
        const { container } = renderUI(<AdminPage />);
        await screen.findByRole("heading", { name: "Admin" });

        const kpis = within(container.querySelector<HTMLElement>(".admin-kpis")!);
        const kpi = (label: string) => kpis.getByText(label).closest<HTMLElement>(".kpi")!;
        expect(within(kpi("Users")).getByText("2")).toBeInTheDocument();
        // the subtitle renders inside its own .kpi__sub element, not bare text
        expect(within(kpi("Users")).getByText("+1 in 30 days")).toHaveClass("kpi__sub");

        const active = kpi("Active users");
        expect(within(active).getByText("1")).toBeInTheDocument();
        expect(within(active).getByText("last 7 days")).toBeInTheDocument();
        expect(within(active).getByText("1").style.color).toBe("var(--m-income)");

        expect(within(kpi("New users")).getByText("last 7 days")).toBeInTheDocument();

        // transactions run through toLocaleString("ru-RU"): 1234 -> "1 234" (U+00A0)
        expect(kpi("Transactions").querySelector<HTMLElement>(".kpi__value")!.textContent).toBe(
            `1${NBSP}234`,
        );
        expect(within(kpi("Transactions")).getByText("all users")).toBeInTheDocument();

        expect(within(kpi("Accounts")).getByText("3")).toBeInTheDocument();
        expect(within(kpi("Bank connections")).getByText("1")).toBeInTheDocument();
        // 1536 bytes -> 1.5 KB (v < 1024 false at B, /1024 = 1.5 < 100 -> toFixed(1))
        expect(within(kpi("Database")).getByText("1.5 KB")).toBeInTheDocument();
        expect(within(kpi("Database")).getByText("on disk")).toBeInTheDocument();
    });

    it("formats byte sizes across unit and rounding boundaries", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        const cases: Array<[number | null, string]> = [
            [null, "—"],
            [0, "0.0 B"],
            [1023, "1023 B"],
            [1024, "1.0 KB"],
            [100 * 1024, "100 KB"],
            [1536 * 1024, "1.5 MB"],
            [5 * 1024 ** 3, "5.0 GB"],
            [2048 * 1024 ** 3, "2048 GB"],
        ];
        for (const [bytes, want] of cases) {
            vi.mocked(api.adminOverview).mockResolvedValue({ ...overview, dbSizeBytes: bytes });
            const { unmount } = renderUI(<AdminPage />);
            await screen.findByRole("heading", { name: "Admin" });
            expect(screen.getByText(want)).toBeInTheDocument();
            unmount();
        }
    });

    it("formats user-row dates, counts and sync badge exactly", async () => {
        renderUI(<AdminPage />);
        await screen.findByRole("heading", { name: "Admin" });
        const row = screen
            .getByRole("cell", { name: "person@example.test" })
            .closest<HTMLElement>("tr")!;

        // createdAt "2026-01-01T12:00:00" -> fmtDate slices to "2026-01-01"
        expect(within(row).getByText("2026-01-01")).toBeInTheDocument();
        // lastLogin -> fmtDt: first 16 chars, "T" -> " "
        expect(within(row).getByText("2026-02-03 12:30")).toBeInTheDocument();
        // lastTransaction already date-only
        expect(within(row).getByText("2026-02-01")).toBeInTheDocument();
        expect(within(row).getByText("2")).toBeInTheDocument();
        // transactions 12 through ru-RU locale (no grouping under 1000)
        expect(within(row).getByText("12")).toBeInTheDocument();
        expect(within(row).getByText("3")).toBeInTheDocument();

        const badge = row.querySelector<HTMLElement>(".admin-sync")!;
        expect(badge).toHaveTextContent("connected");
        // connected -> income tone dot; lastSync appended via fmtDate
        expect(badge.querySelector<HTMLElement>(".admin-sync__dot")!.style.background).toBe(
            "var(--m-income)",
        );
        expect(badge).toHaveTextContent("· 2026-02-04");
        // no lastError -> no title attribute value
        expect(badge).not.toHaveAttribute("title");
    });

    it("shows an em dash for missing dates and no connection", async () => {
        vi.spyOn(api, "adminUsers").mockResolvedValue([
            {
                ...user,
                lastLogin: null,
                createdAt: null,
                lastTransaction: null,
                connection: null,
            },
        ]);
        renderUI(<AdminPage />);
        const row = await findUserRow();
        // three "—" from the three null dates, plus one from the muted no-connection badge
        expect(within(row).getAllByText("—")).toHaveLength(4);
        expect(row.querySelector<HTMLElement>(".admin-muted")!).toHaveTextContent("—");
    });

    it("uses the warning tone for a pending sync without a last-sync date", async () => {
        vi.spyOn(api, "adminUsers").mockResolvedValue([
            {
                ...user,
                connection: { status: "pending", lastSync: null, lastError: null },
            },
        ]);
        renderUI(<AdminPage />);
        const badge = (await findUserRow()).querySelector<HTMLElement>(".admin-sync")!;
        expect(badge).toHaveTextContent("pending");
        expect(badge).not.toHaveTextContent("·");
        expect(badge.querySelector<HTMLElement>(".admin-sync__dot")!.style.background).toBe(
            "var(--m-warning)",
        );
    });

    it("uses the expense tone for an errored sync", async () => {
        vi.spyOn(api, "adminUsers").mockResolvedValue([
            {
                ...user,
                connection: { status: "error", lastSync: "2026-02-04", lastError: "boom" },
            },
        ]);
        renderUI(<AdminPage />);
        const badge = (await findUserRow()).querySelector<HTMLElement>(".admin-sync")!;
        expect(badge.querySelector<HTMLElement>(".admin-sync__dot")!.style.background).toBe(
            "var(--m-expense)",
        );
    });

    it("opens the admin-sql tab with the right key and kind", async () => {
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await screen.findByRole("button", { name: "SQL console" }));
        expect(useStore.getState().tabs).toEqual([
            expect.objectContaining({ kind: "admin-sql", key: "admin-sql", props: {} }),
        ]);
    });

    it("toggles a user detail closed when the same row is clicked again", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        const { user: events } = renderUI(<AdminPage />);
        const row = await findUserRow();

        await events.click(row);
        await screen.findByText("Recent transactions");
        expect(api.adminUserDetail).toHaveBeenCalledExactlyOnceWith(7);

        await events.click(row);
        expect(screen.queryByText("Recent transactions")).not.toBeInTheDocument();
        // clicking the already-open row closes it without another fetch
        expect(api.adminUserDetail).toHaveBeenCalledTimes(1);
    });

    it("resets the delete arming when the pointer leaves the row", async () => {
        vi.spyOn(api, "adminDeleteUser").mockResolvedValue({});
        const { user: events } = renderUI(<AdminPage />);
        await screen.findByRole("heading", { name: "Admin" });
        const remove = screen.getByRole("button", { name: "Delete" });
        await events.click(remove);
        expect(screen.getByRole("button", { name: "Sure?" })).toBeInTheDocument();

        fireEvent.mouseLeave(remove.closest<HTMLElement>("tr")!);
        expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Sure?" })).not.toBeInTheDocument();
        expect(api.adminDeleteUser).not.toHaveBeenCalled();
    });

    it("closes the user tab by key when a user is deleted", async () => {
        vi.spyOn(api, "adminDeleteUser").mockResolvedValue({});
        useStore.setState({
            tabs: [{ id: 1, key: "admin-tx:7", kind: "admin-tx", props: {} }],
        });
        const { user: events } = renderUI(<AdminPage />);
        await screen.findByRole("heading", { name: "Admin" });
        await events.click(screen.getByRole("button", { name: "Delete" }));
        await events.click(screen.getByRole("button", { name: "Sure?" }));
        await waitFor(() => expect(useStore.getState().tabs).toEqual([]));
    });

    it("refetches the dashboard and open detail when adminTick bumps", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await findUserRow());
        await screen.findByText("Recent transactions");
        expect(api.adminOverview).toHaveBeenCalledTimes(1);
        expect(api.adminUserDetail).toHaveBeenCalledTimes(1);

        await waitFor(() => useStore.getState().bumpAdminTick());
        await waitFor(() => expect(api.adminOverview).toHaveBeenCalledTimes(2));
        // the open detail is re-fetched for the same user id
        await waitFor(() => expect(api.adminUserDetail).toHaveBeenCalledTimes(2));
        expect(api.adminUserDetail).toHaveBeenLastCalledWith(7);
    });

    it("renders the detail lists, transaction preview and manage tab args", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue({
            user,
            accounts: [{ id: 1, name: "Card", transactions: 4, balance: 12345 }],
            featureUsage: [{ feature: "sync", count: 1234 }],
            recentLogins: Array.from({ length: 10 }, (_, i) => `2026-02-0${i % 9}T09:00:00`),
            recentTransactions: [
                {
                    id: 1,
                    date: "2026-02-02",
                    description: "",
                    category: "Food",
                    account: "Card",
                    amount: 500,
                },
                {
                    id: 2,
                    date: "2026-02-03",
                    description: "",
                    category: "",
                    account: "Cash",
                    amount: -75,
                },
                {
                    id: 3,
                    date: "2026-02-04",
                    description: "Zero",
                    category: "",
                    account: "Card",
                    amount: 0,
                },
            ],
        });
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await findUserRow());
        const detailEl = (await screen.findByText("Recent transactions")).closest<HTMLElement>(
            ".admin-detail",
        )!;

        // populated lists must not render their empty-state rows
        expect(within(detailEl).queryByText("No accounts")).not.toBeInTheDocument();
        expect(within(detailEl).queryByText("No API activity")).not.toBeInTheDocument();
        expect(within(detailEl).queryByText("Never logged in")).not.toBeInTheDocument();
        expect(within(detailEl).queryByText("No transactions")).not.toBeInTheDocument();
        // account line: name · "4 tx", balance via money() -> "123 ₽" (12345 kop)
        expect(within(detailEl).getByText("· 4 tx")).toBeInTheDocument();
        expect(within(detailEl).getByText("123 ₽")).toBeInTheDocument();
        // feature count 1234 -> ru-RU "1 234"
        expect(within(detailEl).getByText("1 234")).toBeInTheDocument();
        // recent logins are capped at 8
        expect(
            detailEl.querySelectorAll<HTMLElement>(".admin-detail__col .admin-logins")[2]!.children,
        ).toHaveLength(8);

        // description empty -> falls back to category, then em dash
        expect(within(detailEl).getByText("Food")).toBeInTheDocument();
        expect(within(detailEl).getByText("—")).toBeInTheDocument();
        // positive amount gets the income colour, negative does not
        const pos = within(detailEl).getByText("5 ₽");
        expect(pos.style.color).toBe("var(--m-income)");
        // sub-ruble negative amounts are rendered and coloured as zero
        const subRuble = within(detailEl).getAllByText("0 ₽");
        expect(subRuble).toHaveLength(2);
        expect(subRuble[0]!.style.color).toBe("var(--m-income)");
        expect(subRuble[1]!.style.color).toBe("var(--m-income)");

        await events.click(within(detailEl).getByRole("button", { name: "Manage" }));
        expect(useStore.getState().tabs).toEqual([
            expect.objectContaining({
                kind: "admin-tx",
                key: "admin-tx:7",
                props: { user },
            }),
        ]);
    });

    it("caps the recent-transactions preview at five rows", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue({
            user,
            accounts: [],
            featureUsage: [],
            recentLogins: [],
            recentTransactions: Array.from({ length: 8 }, (_, i) => ({
                id: i,
                date: "2026-02-02",
                description: `tx ${i}`,
                account: "Card",
                amount: 100,
            })),
        });
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await findUserRow());
        const table = (await screen.findByText("tx 0")).closest<HTMLElement>("table")!;
        expect(table.querySelectorAll<HTMLElement>("tbody tr")).toHaveLength(5);
        expect(screen.queryByText("tx 5")).not.toBeInTheDocument();
        expect(screen.getByText("tx 4")).toBeInTheDocument();
    });

    it("caps recent logins at twelve in the activity card", async () => {
        vi.spyOn(api, "adminActivity").mockResolvedValue({
            ...activity,
            recentLogins: Array.from({ length: 15 }, (_, i) => ({
                email: `u${i}@example.test`,
                at: "2026-02-03T12:30:00",
            })),
        });
        renderUI(<AdminPage />);
        const list = (await screen.findByText("Recent logins"))
            .closest<HTMLElement>("details")!
            .querySelector<HTMLElement>(".admin-logins")!;
        expect(list.children).toHaveLength(12);
        expect(screen.getByText("u11@example.test")).toBeInTheDocument();
        expect(screen.queryByText("u12@example.test")).not.toBeInTheDocument();
        // a non-empty list must not print the empty-state row
        expect(screen.queryByText("No logins yet")).not.toBeInTheDocument();
    });

    it("surfaces a toast when loading a user detail fails", async () => {
        vi.spyOn(api, "adminUserDetail").mockRejectedValue(new Error("nope"));
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await findUserRow());
        expect(await screen.findByText("Failed to load user")).toBeInTheDocument();
    });

    it("stops before opening a popup when the detail has no recent transactions", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue({
            user,
            accounts: [],
            featureUsage: [],
            recentLogins: [],
            recentTransactions: [],
        });
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await findUserRow());
        await screen.findByText("No transactions");
        expect(screen.queryByRole("button", { name: "Full" })).not.toBeInTheDocument();
        expect(screen.getByText("No accounts")).toBeInTheDocument();
    });

    it("stops paging once a short transaction page comes back", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        vi.spyOn(api, "adminUserTransactions").mockResolvedValueOnce([adminTx(1), adminTx(2)]);
        const popup = { location: "", close: vi.fn() };
        vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
        vi.stubGlobal("URL", {
            createObjectURL: vi.fn(() => "blob:short"),
            revokeObjectURL: vi.fn(),
        });
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await findUserRow());
        await events.click(await screen.findByRole("button", { name: "Full" }));
        await waitFor(() => expect(popup.location).toBe("blob:short"));
        // first page (2 < 1000) ends the loop immediately
        expect(api.adminUserTransactions).toHaveBeenCalledExactlyOnceWith(7, {
            limit: 1000,
            offset: 0,
        });
    });

    it("closes the popup and toasts when the full export fails", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        vi.spyOn(api, "adminUserTransactions").mockRejectedValue(new Error("export boom"));
        const popup = { location: "", close: vi.fn() };
        vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
        const { user: events } = renderUI(<AdminPage />);
        await events.click(await findUserRow());
        await events.click(await screen.findByRole("button", { name: "Full" }));
        await waitFor(() => expect(popup.close).toHaveBeenCalledTimes(1));
        expect(await screen.findByText("Failed to load transactions")).toBeInTheDocument();
    });

    it("downloads every transaction page from the detail", async () => {
        vi.spyOn(api, "adminUserDetail").mockResolvedValue(detail);
        vi.spyOn(api, "adminUserTransactions")
            .mockResolvedValueOnce(Array.from({ length: 1000 }, (_, id) => adminTx(id)))
            .mockResolvedValueOnce([adminTx(1001)]);
        const popup = { location: "", close: vi.fn() };
        vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
        vi.stubGlobal("URL", {
            createObjectURL: vi.fn(() => "blob:test"),
            revokeObjectURL: vi.fn(),
        });
        const { user: events } = renderUI(<AdminPage />);
        await screen.findByRole("heading", { name: "Admin" });
        await events.click(
            screen.getByRole("cell", { name: "person@example.test" }).closest<HTMLElement>("tr")!,
        );
        await events.click(await screen.findByRole("button", { name: "Full" }));
        await waitFor(() => expect(api.adminUserTransactions).toHaveBeenCalledTimes(2));
        expect(api.adminUserTransactions).toHaveBeenLastCalledWith(7, {
            limit: 1000,
            offset: 1000,
        });
        expect(popup.location).toBe("blob:test");
    });
});
