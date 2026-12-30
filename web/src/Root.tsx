import { StageNotice } from "./StageNotice.jsx";
import AuthPending from "./components/AuthPending.jsx";
import { SsoCallback } from "./components/SsoButton.jsx";
import { Suspense, lazy, useEffect, useLayoutEffect, useState } from "react";
import { MantineProvider } from "@mantine/core";
import { NotificationCenter } from "./ui/NotificationCenter.js";
import { BrowserRouter, Routes, Route, Navigate, useMatch } from "react-router-dom";
import { useColorScheme } from "@mantine/hooks";
import PageLoader, { LoaderOverlay } from "./components/PageLoader.jsx";
import App from "./App.jsx";
import LoginPage from "./pages/LoginPage.jsx";
import LogoutPage from "./pages/LogoutPage.jsx";
import NotFound from "./components/NotFound.jsx";
import { useStore } from "./store.js";
import { theme as mantineTheme } from "./ui/theme.js";
import type { ThemePreference } from "./types.js";

// the marketing/docs bundle (react-markdown and friends) is not needed inside
// the app itself, so it loads on demand
const Shell = lazy(() => import("./components/Shell.jsx"));
const Landing = lazy(() => import("./components/Landing.jsx"));
const MarkdownPage = lazy(() => import("./components/MarkdownPage.jsx"));
const DiagramPage = lazy(() => import("./components/DiagramPage.jsx"));

function LoginRoute() {
    const user = useStore((s) => s.user);
    const authChecked = useStore((s) => s.authChecked);
    const checkAuth = useStore((s) => s.checkAuth);

    useEffect(() => {
        if (!authChecked) void checkAuth();
    }, [authChecked, checkAuth]);

    if (!authChecked) {
        return <AuthPending />;
    }
    if (user) return <Navigate to="/budget" replace />;
    return <LoginPage />;
}

function readTheme(demo: boolean): ThemePreference {
    const fallback = demo ? "system" : "light";
    try {
        const saved = demo ? sessionStorage.getItem("demo-theme") : localStorage.getItem("theme");
        return saved === "dark" || saved === "system" || saved === "light" ? saved : fallback;
    } catch {
        return fallback;
    }
}

function storeTheme(value: ThemePreference, demo: boolean) {
    try {
        if (demo) sessionStorage.setItem("demo-theme", value);
        else localStorage.setItem("theme", value);
    } catch {
        /* storage unavailable (private mode, sandboxed) — theme just won't persist */
    }
}

export default function Root() {
    return (
        <BrowserRouter>
            <ThemedSite />
        </BrowserRouter>
    );
}

function ThemedSite() {
    const demo = useMatch({ path: "/demo/*", caseSensitive: true }) !== null;
    const [enteredDemo] = useState(demo);
    // Never let pending writes, tab state or an identity survive a workspace boundary.
    useLayoutEffect(() => {
        if (demo !== enteredDemo) window.location.reload();
    }, [demo, enteredDemo]);
    const [saved, setSaved] = useState(() => readTheme(false));
    const [demoTheme, setDemoTheme] = useState(() => readTheme(true));
    const preference = demo ? demoTheme : saved;
    const systemTheme = useColorScheme(undefined, { getInitialValueInEffect: false });
    const theme = preference === "system" ? systemTheme : preference;
    function changeTheme(value: ThemePreference) {
        if (demo) setDemoTheme(value);
        else setSaved(value);
        storeTheme(value, demo);
    }
    const toggleTheme = () => changeTheme(theme === "light" ? "dark" : "light");

    // the whole app keys its dark variant off body.theme-dark; keep that class in
    // sync with the theme state (an inline script in index.html sets it pre-paint)
    useLayoutEffect(() => {
        document.body.classList.toggle("theme-dark", theme === "dark");
    }, [theme]);

    // MantineProvider drives its own dark styles via data-mantine-color-scheme
    if (demo !== enteredDemo) return <PageLoader />;
    const app = <App theme={preference} onThemeChange={changeTheme} />;

    return (
        <MantineProvider theme={mantineTheme} forceColorScheme={theme}>
            <StageNotice host={window.location.hostname} demo={demo} />
            <WorkspaceNotifications demo={demo} />
            <Suspense fallback={<PageLoader />}>
                <Routes>
                    {/* marketing landing + documentation share the docs Shell */}
                    <Route element={<Shell theme={theme} onToggleTheme={toggleTheme} />}>
                        <Route path="/welcome" element={<Landing />} />
                        <Route
                            path="/docs"
                            element={<Navigate to="/docs/getting-started" replace />}
                        />
                        <Route path="/docs/:slug" element={<MarkdownPage />} />
                    </Route>
                    {/* the diagram viewer owns the whole viewport, so it sits outside the Shell */}
                    <Route path="/docs/:slug/diagram/:index" element={<DiagramPage />} />
                    <Route path="/" element={app} />
                    <Route path="/oidc/callback" element={<SsoCallback />} />
                    <Route path="/login" element={<LoginRoute />} />
                    <Route path="/logout" element={<LogoutPage />} />
                    <Route path="/demo" element={app} />
                    <Route path="/demo/:page" element={app} />
                    <Route path="/budget" element={app} />
                    <Route path="/dashboard" element={app} />
                    <Route path="/transactions" element={app} />
                    <Route path="/accounts" element={app} />
                    <Route path="/rules" element={app} />
                    <Route path="/categories" element={app} />
                    <Route path="/settings" element={app} />
                    <Route path="/admin" element={app} />
                    <Route path="*" element={<NotFound />} />
                </Routes>
            </Suspense>
            <LoaderOverlay />
        </MantineProvider>
    );
}

function WorkspaceNotifications({ demo }: { demo: boolean }) {
    const userId = useStore((s) => s.user?.id);
    if (!demo && userId == null) return null;
    const scope = demo ? "demo" : `user:${String(userId)}`;
    return <NotificationCenter key={scope} scope={scope} />;
}
