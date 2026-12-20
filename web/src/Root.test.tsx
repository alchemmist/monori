import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent } from "@testing-library/react";
import type { ComponentProps } from "react";
import type App from "./App.jsx";
import Root from "./Root.jsx";
import { useStore } from "./store.js";
import { renderUI, screen, waitFor, resetStore } from "./test/render.jsx";
interface ThemeProps {
    theme: "light" | "dark";
    onToggleTheme: () => void;
}

vi.mock("./App.jsx", async () => {
    const { default: SettingsPage } = await import("./pages/SettingsPage.jsx");
    return {
        default: (props: ComponentProps<typeof App>) => (
            <SettingsPage {...props} onMigrate={() => {}} />
        ),
    };
});

vi.mock("./components/Shell.jsx", async () => {
    const { Outlet } = await import("react-router-dom");
    return {
        default: ({ theme, onToggleTheme }: ThemeProps) => (
            <div>
                <span>Shell: {theme}</span>
                <button onClick={onToggleTheme}>Toggle shell theme</button>
                <Outlet />
            </div>
        ),
    };
});

// Ensure localStorage is available for jsdom
const existingStorage: unknown = Reflect.get(globalThis, "localStorage");
if (existingStorage == null) {
    const data = new Map<string, string>();
    globalThis.localStorage = {
        get length() {
            return data.size;
        },
        key: (index) => [...data.keys()][index] ?? null,
        getItem: (key) => data.get(key) ?? null,
        setItem: (key, value) => void data.set(key, String(value)),
        removeItem: (key) => void data.delete(key),
        clear: () => data.clear(),
    };
}

vi.mock("./components/Landing.jsx", () => ({
    default: () => <div>Landing</div>,
}));

vi.mock("./components/MarkdownPage.jsx", () => ({
    default: () => <div>MarkdownPage</div>,
}));

vi.mock("./components/DiagramPage.jsx", () => ({
    default: () => <div>DiagramPage</div>,
}));

vi.mock("./pages/LoginPage.jsx", () => ({
    default: () => <div>LoginPage</div>,
}));

describe("Root", () => {
    beforeEach(() => {
        resetStore();
        localStorage.clear();
        window.history.replaceState({}, "", "/");
    });

    it("unmounts an open inbox on logout without restoring focus to a detached tab", () => {
        useStore.setState({ user: { id: 8, email: "member@example.com" } });
        renderUI(<Root />);
        const tab = screen.getByLabelText("Notifications, 0 unread");
        fireEvent.click(tab);
        expect(screen.getByRole("dialog")).toBeInTheDocument();
        const focus = vi.spyOn(tab, "focus");
        act(() => useStore.getState().logout());
        fireEvent.keyDown(document.body, { key: "Escape", code: "Escape" });
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        expect(tab).not.toBeInTheDocument();
        expect(focus).not.toHaveBeenCalled();
    });

    it("only exposes the inbox inside demo or authenticated workspaces", () => {
        const view = renderUI(<Root />);
        expect(screen.queryByLabelText(/Notifications,/)).not.toBeInTheDocument();
        act(() => useStore.setState({ user: { id: 8, email: "member@example.com" } }));
        expect(screen.getByLabelText("Notifications, 0 unread")).toBeInTheDocument();
        expect(localStorage.getItem("monori:notifications:v1:user:8")).toBeNull();
        view.unmount();
        resetStore();
        window.history.replaceState({}, "", "/demo/dashboard");
        renderUI(<Root />);
        expect(screen.getByLabelText("Notifications, 0 unread")).toBeInTheDocument();
        expect(localStorage.getItem("monori:notifications:v1:demo")).toBeNull();
    });

    it("follows live device changes for a saved system preference", async () => {
        const query = "(prefers-color-scheme: dark)";
        const original = window.matchMedia.bind(window);
        const events = new EventTarget();
        const media = Object.assign(original(query), {
            matches: true,
            addEventListener: events.addEventListener.bind(events),
            removeEventListener: events.removeEventListener.bind(events),
        });
        const spy = vi
            .spyOn(window, "matchMedia")
            .mockImplementation((q) => (q === query ? media : original(q)));
        const toggle = vi.spyOn(document.body.classList, "toggle");
        try {
            localStorage.setItem("theme", "system");
            const { user } = renderUI(<Root />);
            expect(document.body).toHaveClass("theme-dark");
            expect(toggle.mock.calls.find(([name]) => name === "theme-dark")).toEqual([
                "theme-dark",
                true,
            ]);
            const system = await screen.findByRole("radio", { name: "System" });
            expect(system).toBeChecked();
            function change(matches: boolean) {
                media.matches = matches;
                act(() => {
                    events.dispatchEvent(Object.assign(new Event("change"), { matches }));
                });
            }
            change(false);
            expect(document.body).not.toHaveClass("theme-dark");
            expect(localStorage.getItem("theme")).toBe("system");
            expect(system).toBeChecked();
            await user.click(screen.getByText("Light"));
            expect(localStorage.getItem("theme")).toBe("light");
            change(true);
            expect(document.body).not.toHaveClass("theme-dark");
            await user.click(screen.getByText("System"));
            expect(system).toBeChecked();
            expect(localStorage.getItem("theme")).toBe("system");
            expect(document.body).toHaveClass("theme-dark");
        } finally {
            toggle.mockRestore();
            spy.mockRestore();
        }
    });

    it("reads theme from localStorage on mount", () => {
        localStorage.setItem("theme", "dark");
        renderUI(<Root />);
        expect(document.body).toHaveClass("theme-dark");
    });

    it("defaults to light theme if not in localStorage", () => {
        renderUI(<Root />);
        expect(document.body).not.toHaveClass("theme-dark");
    });

    it("continues with a light theme when storage cannot be read", () => {
        vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
            throw new Error("storage disabled");
        });
        renderUI(<Root />);
        expect(document.body).not.toHaveClass("theme-dark");
        vi.restoreAllMocks();
    });

    it("routes marketing, documentation and diagram URLs to their lazy pages", async () => {
        window.history.replaceState({}, "", "/welcome");
        renderUI(<Root />);
        expect(await screen.findByText("Landing")).toBeInTheDocument();
        expect(screen.getByText("Shell: light")).toBeInTheDocument();

        window.history.replaceState({}, "", "/docs/getting-started");
        window.dispatchEvent(new PopStateEvent("popstate"));
        expect(await screen.findByText("MarkdownPage")).toBeInTheDocument();

        window.history.replaceState({}, "", "/docs/example/diagram/0");
        window.dispatchEvent(new PopStateEvent("popstate"));
        expect(await screen.findByText("DiagramPage")).toBeInTheDocument();
    });

    it("redirects /docs to getting started", async () => {
        window.history.replaceState({}, "", "/docs");
        renderUI(<Root />);
        expect(await screen.findByText("MarkdownPage")).toBeInTheDocument();
        expect(window.location.pathname).toBe("/docs/getting-started");
    });

    it("shows the login page after confirming there is no active session", async () => {
        const checkAuth = vi.fn();
        useStore.setState({ authChecked: true, user: null, checkAuth });
        window.history.replaceState({}, "", "/login");

        renderUI(<Root />);

        expect(await screen.findByText("LoginPage")).toBeInTheDocument();
        expect(checkAuth).not.toHaveBeenCalled();
    });

    it("checks for an existing session before showing the login page", async () => {
        let release = () => {};
        const checkAuth = vi.fn(
            () =>
                new Promise<void>((resolve) => {
                    release = () => {
                        useStore.setState({ authChecked: true, user: null });
                        resolve();
                    };
                }),
        );
        useStore.setState({ authChecked: false, checkAuth });
        window.history.replaceState({}, "", "/login");

        renderUI(<Root />);

        await waitFor(() => expect(checkAuth).toHaveBeenCalledOnce());
        expect(screen.queryByText("LoginPage")).not.toBeInTheDocument();
        await act(async () => release());
        expect(await screen.findByText("LoginPage")).toBeInTheDocument();
    });

    it("redirects authenticated users away from the login page", async () => {
        useStore.setState({
            authChecked: true,
            user: { id: 1, email: "user@example.com" },
        });
        window.history.replaceState({}, "", "/login");

        renderUI(<Root />);

        expect(await screen.findByRole("radio", { name: "Light" })).toBeChecked();
        expect(window.location.pathname).toBe("/budget");
    });

    it("overrides a dark system preference with light from the shell", async () => {
        window.history.replaceState({}, "", "/welcome");
        localStorage.setItem("theme", "system");
        const media = window.matchMedia("(prefers-color-scheme: dark)");
        const spy = vi
            .spyOn(window, "matchMedia")
            .mockReturnValue(Object.assign(media, { matches: true }));
        try {
            const { user } = renderUI(<Root />);
            expect(await screen.findByText("Shell: dark")).toBeInTheDocument();
            await user.click(screen.getByRole("button", { name: "Toggle shell theme" }));
            expect(localStorage.getItem("theme")).toBe("light");
            expect(document.body).not.toHaveClass("theme-dark");
        } finally {
            spy.mockRestore();
        }
    });

    it("toggles and persists theme from both route shells", async () => {
        window.history.replaceState({}, "", "/welcome");
        const { user } = renderUI(<Root />);
        await screen.findByText("Landing");
        await user.click(screen.getByRole("button", { name: "Toggle shell theme" }));
        expect(document.body).toHaveClass("theme-dark");
        expect(localStorage.getItem("theme")).toBe("dark");

        window.history.replaceState({}, "", "/");
        window.dispatchEvent(new PopStateEvent("popstate"));
        await user.click(await screen.findByText("Light"));
        await waitFor(() => expect(document.body).not.toHaveClass("theme-dark"));
        expect(localStorage.getItem("theme")).toBe("light");
    });
});
