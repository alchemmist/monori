import { NewYear } from "../components/NewYear.jsx";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { fireEvent, renderUI, resetStore, screen, setPath, waitFor } from "../test/render.jsx";
import { buildSnapshot } from "../test/render.js";
import { useStore } from "../store.js";
import SettingsPage from "./SettingsPage.jsx";

vi.mock("../api.js", () => ({
    api: { exportXlsx: vi.fn(), rotateMcpToken: vi.fn(), revokeMcpToken: vi.fn() },
}));
import { api } from "../api.js";

function renderSettings(page: ReactElement) {
    return renderUI(<MemoryRouter initialEntries={["/settings"]}>{page}</MemoryRouter>);
}

describe("SettingsPage", () => {
    afterEach(() => {
        resetStore();
        setPath("/");
    });

    it("turns off seasonal decorations immediately and remembers the choice", async () => {
        vi.useFakeTimers({ toFake: ["Date"] });
        try {
            vi.setSystemTime(new Date(2026, 11, 25));
            const page = (
                <>
                    <NewYear />
                    <SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />
                </>
            );
            const first = renderSettings(page);
            expect(first.container.querySelector(".winter-snow")).toBeInTheDocument();
            fireEvent.click(screen.getByLabelText("New Year decorations"));
            await waitFor(() => expect(first.container.querySelector(".winter-snow")).toBeNull());
            first.unmount();
            const second = renderSettings(page);
            expect(screen.getByLabelText("New Year decorations")).not.toBeChecked();
            fireEvent.click(screen.getByLabelText("New Year decorations"));
            await waitFor(() =>
                expect(second.container.querySelector(".winter-snow")).toBeInTheDocument(),
            );
        } finally {
            vi.useRealTimers();
        }
    });

    it("shows account, appearance and data controls for a signed-in user", () => {
        useStore.setState({
            user: { id: 1, email: "me@example.com", createdAt: "2026-01-02", isAdmin: true },
        });
        const toggle = vi.fn();
        renderSettings(<SettingsPage theme="light" onThemeChange={toggle} onMigrate={vi.fn()} />);
        expect(screen.getByText("me@example.com")).toBeInTheDocument();
        expect(screen.getByText("Joined 02.01.2026")).toBeInTheDocument();
        expect(screen.getByText("Admin")).toBeInTheDocument();
        expect(
            screen.getByRole("button", { name: /migrate from spreadsheet/i }),
        ).toBeInTheDocument();
    });

    it("shows a new MCP credential once and clears it on revocation", async () => {
        useStore.setState({ user: { id: 1, email: "me@example.com" } });
        vi.mocked(api.rotateMcpToken).mockResolvedValue({ token: "test-secret" });
        vi.mocked(api.revokeMcpToken).mockResolvedValue(undefined);
        const { user } = renderSettings(
            <SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />,
        );
        expect(screen.getByDisplayValue(`${window.location.origin}/api/mcp`)).toBeInTheDocument();
        expect(screen.getByRole("link", { name: "Setup guide" })).toHaveAttribute(
            "href",
            "/docs/mcp",
        );
        await user.click(screen.getByRole("button", { name: "Create MCP token" }));
        expect(await screen.findByDisplayValue("test-secret")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Revoke access" }));
        expect(await screen.findByText("MCP access revoked.")).toBeInTheDocument();
        expect(screen.queryByDisplayValue("test-secret")).not.toBeInTheDocument();
    });

    it("copies and hides the personal token and reports failed updates", async () => {
        useStore.setState({ user: { id: 1, email: "me@example.com" } });
        vi.mocked(api.rotateMcpToken)
            .mockResolvedValueOnce({ token: "personal" })
            .mockRejectedValueOnce(new Error("offline"));
        const { user } = renderSettings(
            <SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />,
        );
        const create = screen.getByRole("button", { name: "Create MCP token" });
        await user.click(create);
        const secret = await screen.findByDisplayValue("personal");
        expect(secret).toHaveAttribute("readonly");
        await user.click(screen.getByRole("button", { name: "Copy token" }));
        expect(await screen.findByText("Copied")).toBeInTheDocument();
        expect(await navigator.clipboard.readText()).toBe("personal");
        await user.click(screen.getByRole("button", { name: "Hide token" }));
        expect(secret).not.toBeInTheDocument();
        await user.click(create);
        expect(
            await screen.findByText("Could not update MCP access. Please try again."),
        ).toBeInTheDocument();
        expect(create).toBeEnabled();
    });

    it("starts migration through its control", async () => {
        useStore.setState({ user: { id: 1, email: "me@example.com" } });
        const migrate = vi.fn();
        const { user } = renderSettings(
            <SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={migrate} />,
        );
        await user.click(screen.getByRole("button", { name: /migrate from spreadsheet/i }));
        expect(migrate).toHaveBeenCalledOnce();
    });

    it("flips the theme only when the other segment is picked", async () => {
        useStore.setState({ user: { id: 1, email: "me@example.com" } });
        const toggle = vi.fn();
        const { user } = renderSettings(
            <SettingsPage theme="light" onThemeChange={toggle} onMigrate={vi.fn()} />,
        );
        expect(screen.getByRole("radio", { name: "Light" })).toBeChecked();

        // a checked radio emits no change on click, so replay the event React would see
        const light = screen.getByRole<HTMLInputElement>("radio", { name: "Light" });
        light.checked = false;
        fireEvent.click(light);
        expect(toggle).not.toHaveBeenCalled();

        await user.click(screen.getByText("Dark"));
        expect(toggle).toHaveBeenCalledWith("dark");
        await user.click(screen.getByText("System"));
        expect(toggle).toHaveBeenLastCalledWith("system");
    });

    it("shows no join date or admin badge for a plain account", () => {
        useStore.setState({ user: { id: 1, email: "plain@example.com" } });
        renderSettings(<SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />);
        expect(screen.getByText("plain@example.com")).toBeInTheDocument();
        expect(screen.queryByText("Admin")).not.toBeInTheDocument();
        expect(screen.queryByText(/^Joined/)).not.toBeInTheDocument();
    });

    it("changes reporting currency and reports success", async () => {
        useStore.setState({
            user: { id: 1, email: "plain@example.com", baseCurrency: "RUB" },
            setBaseCurrency: vi.fn().mockResolvedValue(undefined),
        });
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { user } = renderSettings(
            <SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />,
        );
        await user.click(screen.getByRole("button", { name: /RUB/ }));
        await user.click(await screen.findByRole("option", { name: /USD/, hidden: true }));
        await waitFor(() =>
            expect(useStore.getState().setBaseCurrency).toHaveBeenCalledWith("USD"),
        );
        expect(notify).toHaveBeenCalledWith({ title: "Now reporting in USD", theme: "success" });
    });

    it("reports a reporting-currency change failure", async () => {
        useStore.setState({
            user: { id: 1, email: "plain@example.com", baseCurrency: "RUB" },
            setBaseCurrency: vi.fn().mockRejectedValue(new Error("reprice failed")),
        });
        const notify = vi.spyOn(useStore.getState(), "notify");
        const { user } = renderSettings(
            <SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />,
        );
        await user.click(screen.getByRole("button", { name: /RUB/ }));
        await user.click(await screen.findByRole("option", { name: /USD/, hidden: true }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith({
                title: "Could not change the reporting currency",
                theme: "danger",
                content: "Error: reprice failed",
            }),
        );
    });

    it("downloads the exported workbook and reports an API error", async () => {
        useStore.setState({ user: { id: 1, email: "me@example.com" } });
        const create = vi.fn(() => "blob:test"),
            revoke = vi.fn(),
            click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
        Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
        const blob = new Blob(["xlsx"]);
        vi.mocked(api.exportXlsx).mockResolvedValueOnce(blob);
        const { user } = renderSettings(
            <SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />,
        );
        await user.click(screen.getByRole("button", { name: /export to excel/i }));
        await waitFor(() => expect(click).toHaveBeenCalledOnce());
        expect(create).toHaveBeenCalledExactlyOnceWith(blob);
        const anchor: unknown = click.mock.instances[0];
        expect(anchor).toBeInstanceOf(HTMLAnchorElement);
        if (!(anchor instanceof HTMLAnchorElement)) throw new Error("expected download anchor");
        expect(anchor).toHaveAttribute("download", "monori-export.xlsx");
        expect(anchor).toHaveAttribute("href", "blob:test");
        expect(anchor.isConnected).toBe(false);

        vi.mocked(api.exportXlsx).mockRejectedValueOnce(new Error("No export"));
        await user.click(screen.getByRole("button", { name: /export to excel/i }));
        expect(await screen.findByText("No export")).toBeInTheDocument();

        vi.mocked(api.exportXlsx).mockResolvedValueOnce(blob);
        await user.click(screen.getByRole("button", { name: /export to excel/i }));
        await waitFor(() => expect(screen.queryByText("No export")).not.toBeInTheDocument());
    });

    it("hides identity on the public demo", () => {
        setPath("/demo");
        renderSettings(<SettingsPage theme="dark" onThemeChange={vi.fn()} onMigrate={vi.fn()} />);
        expect(screen.queryByText("Account")).not.toBeInTheDocument();
        expect(screen.getByText("Appearance")).toBeInTheDocument();
    });
    it("uses the snapshot currency and shows progress until repricing completes", async () => {
        let finish!: () => void;
        const change = vi.fn().mockReturnValue(
            new Promise<void>((resolve) => {
                finish = resolve;
            }),
        );
        useStore.setState({
            user: { id: 1, email: "u@example.com", baseCurrency: "EUR" },
            snapshot: buildSnapshot({ baseCurrency: "USD" }),
            setBaseCurrency: change,
        });
        const { user } = renderSettings(
            <SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />,
        );
        const select = screen.getByRole("button", { name: /USD/ });
        expect(select).toBeEnabled();
        expect(screen.queryByText("Repricing the ledger…")).not.toBeInTheDocument();
        await user.click(select);
        await user.click(await screen.findByRole("option", { name: /USD/, hidden: true }));
        expect(change).not.toHaveBeenCalled();
        await user.click(select);
        await user.click(await screen.findByRole("option", { name: /EUR/, hidden: true }));
        expect(change).toHaveBeenCalledExactlyOnceWith("EUR");
        expect(screen.getByText("Repricing the ledger…")).toBeInTheDocument();
        finish();
        await waitFor(() =>
            expect(screen.queryByText("Repricing the ledger…")).not.toBeInTheDocument(),
        );
    });

    it("uses the user currency before a snapshot is available", () => {
        useStore.setState({
            user: { id: 1, email: "u@example.com", baseCurrency: "EUR" },
            snapshot: null,
        });
        renderSettings(<SettingsPage theme="light" onThemeChange={vi.fn()} onMigrate={vi.fn()} />);
        expect(screen.getByRole("button", { name: /EUR/ })).toBeEnabled();
    });
});
