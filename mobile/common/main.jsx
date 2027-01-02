import { t } from "./labels.js";
import "./export.js";
import { native, isolateDemo, capabilities } from "@platform/bridge.js";
import { useColorScheme } from "@mantine/hooks";
import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "@mantine/core/styles.css";
import "@mantine/charts/styles.css";
import "@mantine/notifications/styles.css";
import "@web/ui/mantine.css";
import "@web/theme.css";
import "@web/app.css";
import "./door.css";
import "./mobile.css";
import "./navigation.css";

function Connect() {
    const scheme = useColorScheme();
    const [address, setAddress] = useState("");
    const [policy, setPolicy] = useState(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");
    const [unlock, setUnlock] = useState(false);
    const [register, setRegister] = useState(false);
    const [waiting, setWaiting] = useState(false);
    const [Workspace, setWorkspace] = useState(null);
    useEffect(() => {
        if (!capabilities.accounts) return;
        native("biometrics")
            .then((r) => setUnlock(r.available && r.saved))
            .catch(() => {});
        native("server").then(
            ({ server }) => setAddress(server),
            (e) => setError(e.message),
        );
    }, []);
    async function run(task) {
        if (loading) return;
        setLoading(true);
        setError("");
        try {
            await task();
        } catch (e) {
            setError(e.message);
        } finally {
            setLoading(false);
            setWaiting(false);
        }
    }
    async function enter(token) {
        try {
            await workspace(false, token);
        } catch (error) {
            if (capabilities.resetOnFailedVerification) monoriMemory.removeItem("monori_token");
            throw error;
        }
    }
    async function workspace(demo, token) {
        if (demo) isolateDemo();
        else monoriMemory.setItem("monori_token", token);
        monoriMemory.setItem("theme", "system");
        history.replaceState(null, "", demo ? "/demo/dashboard" : "/dashboard");
        const { useStore } = await import("@web/store.ts");
        if (demo) {
            // Web demos now start a remote session. Mobile stays local for this document.
            const { createDemoView } = await import("@web/demo/demoData.ts");
            const { ensureKernelReady } = await import("@web/engine/kernel.ts");
            await ensureKernelReady();
            useStore.setState({
                authChecked: true,
                user: { id: 1, email: "demo@example.test" },
                snapshot: createDemoView(),
                loading: false,
                checkAuth: async () => {},
                load: async () => null,
            });
        } else await useStore.getState().checkAuth();
        if (!demo && !useStore.getState().user)
            throw new Error("Could not verify sign-in. Please try again.");
        const { default: Root } = await import("@web/Root.tsx");
        const { default: Quick } = await import("./Quick.jsx");
        setWorkspace(() => () => (
            <>
                <Root />
                <Quick />
            </>
        ));
    }
    if (Workspace) return <Workspace />;
    function submit(event) {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const password = event.currentTarget.elements.namedItem("password");
        if (password instanceof HTMLInputElement) password.value = "";
        void run(async () => {
            if (!policy) {
                const next = await native("connect", { address });
                setUnlock(false);
                setAddress(next.server);
                setPolicy(next);
                return;
            }
            const { token } = await native("login", {
                email: form.get("email").trim(),
                password: form.get("password"),
                register,
            });
            await enter(token);
        });
    }
    return (
        <main className={scheme === "dark" ? "door theme-dark" : "door"}>
            <form onSubmit={submit}>
                <header>
                    <img src="/favicon.svg" width="44" alt="" />
                    Monori
                </header>
                {capabilities.accounts && (
                    <>
                        <h1>
                            {t(
                                !policy
                                    ? "Connect to your server"
                                    : register
                                      ? "Create account"
                                      : "Sign in",
                            )}
                        </h1>
                        {!policy ? (
                            <>
                                <p>{t("Use the address where you open Monori in your browser.")}</p>
                                {unlock && (
                                    <button
                                        type="button"
                                        disabled={loading}
                                        onClick={() =>
                                            run(async () => enter((await native("unlock")).token))
                                        }
                                    >
                                        {t("Unlock")} {address}
                                    </button>
                                )}
                                <label>
                                    {t("Server address")}
                                    <input
                                        required
                                        autoCapitalize="none"
                                        autoCorrect="off"
                                        type="text"
                                        inputMode="url"
                                        autoComplete="off"
                                        placeholder="budget.example.org"
                                        value={address}
                                        onChange={(e) => {
                                            setUnlock(false);
                                            setAddress(e.target.value);
                                        }}
                                    />
                                </label>
                            </>
                        ) : (
                            <>
                                <p>{address}</p>
                                {policy.enabled && capabilities.personal && (
                                    <p>
                                        {t(
                                            "For SSO, open Monori in Safari. This build cannot receive browser sign-in callbacks.",
                                        )}
                                    </p>
                                )}
                                {policy.enabled && !capabilities.personal && (
                                    <button
                                        type="button"
                                        disabled={loading && !waiting}
                                        onClick={() =>
                                            waiting
                                                ? native("cancel")
                                                : run(async () => {
                                                      setWaiting(true);
                                                      await enter((await native("sso")).token);
                                                  })
                                        }
                                    >
                                        {t(waiting ? "Cancel browser sign-in" : "Sign in with SSO")}
                                    </button>
                                )}
                                {policy.enabled &&
                                    capabilities.linkSettings !== false &&
                                    !waiting && (
                                        <details>
                                            <summary>
                                                {t("Browser not returning to Monori?")}
                                            </summary>
                                            <p>
                                                {t(
                                                    "Enable Open supported links, add the server domain, then start SSO again. In Firefox, also allow opening links in apps.",
                                                )}
                                            </p>
                                            <button
                                                type="button"
                                                onClick={() => run(() => native("linkSettings"))}
                                            >
                                                {t("Open link settings")}
                                            </button>
                                        </details>
                                    )}
                                {!policy.ssoOnly && !waiting && (
                                    <>
                                        <label>
                                            {t("Email")}
                                            <input
                                                name="email"
                                                autoCapitalize="none"
                                                autoCorrect="off"
                                                maxLength={254}
                                                type="email"
                                                autoComplete="username"
                                                required
                                            />
                                        </label>
                                        <label>
                                            {t("Password")}
                                            <input
                                                name="password"
                                                type="password"
                                                minLength={register ? 8 : undefined}
                                                required
                                                autoComplete={
                                                    register ? "new-password" : "current-password"
                                                }
                                            />
                                        </label>
                                    </>
                                )}
                            </>
                        )}
                    </>
                )}
                {error && <div role="alert">{t(error)}</div>}
                {capabilities.accounts && !policy?.ssoOnly && !waiting && (
                    <button disabled={loading}>
                        {t(
                            loading
                                ? "Connecting…"
                                : !policy
                                  ? "Connect"
                                  : register
                                    ? "Create account"
                                    : "Sign in",
                        )}
                    </button>
                )}
                {!policy && (
                    <button
                        className="open-demo"
                        type="button"
                        disabled={loading}
                        onClick={() => run(() => workspace(true))}
                    >
                        {t("Open demo")}
                    </button>
                )}
                {policy && !loading && (
                    <footer>
                        {!policy.ssoOnly && (
                            <button type="button" onClick={() => setRegister(!register)}>
                                {t(register ? "Sign in" : "Register")}
                            </button>
                        )}
                        <button
                            data-back
                            type="button"
                            onClick={() => {
                                setPolicy(null);
                                setRegister(false);
                                setError("");
                            }}
                        >
                            {t("Change server")}
                        </button>
                    </footer>
                )}
            </form>
        </main>
    );
}
createRoot(document.getElementById("root")).render(<Connect />);

// WebView applies Android font scale after CSS layout. Adapt controls to measured text.
function adaptText() {
    const probe = document.createElement("span");
    probe.style.cssText = "position:fixed;visibility:hidden;font-size:16px";
    probe.textContent = "Aa";
    document.body.append(probe);
    document.documentElement.classList.toggle(
        "large-type",
        parseFloat(getComputedStyle(probe).fontSize) > 19,
    );
    probe.remove();
}
window.addEventListener("resize", adaptText);
adaptText();
