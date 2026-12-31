import { androidReturn, nativeState } from "./androidReturn.js";
import { afterEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import SsoButton, { SsoCallback } from "./SsoButton.jsx";

afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
    sessionStorage.clear();
});

it("does not offer SSO without a configured provider", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ enabled: false })));
    render(<SsoButton />);
    expect(screen.queryByRole("button")).toBeNull();
});

it("requires a local session to initiate linking", async () => {
    const request = vi.fn().mockResolvedValue(Response.json({ enabled: true }));
    vi.stubGlobal("fetch", request);
    render(<SsoButton link />);
    fireEvent.click(await screen.findByRole("button", { name: "Link SSO to this account" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(request).toHaveBeenCalledTimes(1);
});

it("does not exchange an unsolicited callback and scrubs the URL", async () => {
    const request = vi.fn();
    vi.stubGlobal("fetch", request);
    window.history.replaceState(null, "", "/oidc/callback?state=unknown&code=code");
    render(<SsoCallback />);
    expect(screen.getByRole("heading", { level: 1, name: "Monori" })).toBeInTheDocument();
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Completing sign-in…");
    expect(await screen.findByText(/expired/)).toBe(status);
    expect(status).not.toHaveClass("login__pending");
    expect(screen.getByRole("link", { name: "Return to sign in" })).toHaveAttribute(
        "href",
        "/login",
    );
    expect(window.location.search).toBe("");
    expect(request).not.toHaveBeenCalled();
});

it("finishes a pending browser transaction on Android instead of offering an app return", async () => {
    vi.stubGlobal("navigator", { userAgent: "Android" });
    vi.stubGlobal("location", new URL("https://example.org/oidc/callback?state=test&code=ok"));
    sessionStorage.setItem(
        "monori_oidc_transaction",
        JSON.stringify({ transaction: "pending", link: false }),
    );
    const request = vi.fn().mockResolvedValue(new Response(null, { status: 403 }));
    vi.stubGlobal("fetch", request);
    render(<SsoCallback />);
    expect(await screen.findByText(/does not have access/)).toBeInTheDocument();
    expect(request).toHaveBeenCalledWith("/api/auth/oidc/finish", expect.anything());
    expect(screen.queryByRole("button", { name: "Open Monori" })).toBeNull();
});

it("offers a manual Android return without exchanging or retaining the query in history", async () => {
    vi.stubGlobal("navigator", { userAgent: "Android" });
    const request = vi.fn();
    vi.stubGlobal("fetch", request);
    window.history.replaceState(null, "", "/oidc/callback?state=test&code=ok");
    const url = new URL("https://example.org/oidc/callback?state=test&code=ok&access_token=secret");
    expect(androidReturn(url, "Android")).toBe(
        "intent://example.org/oidc/callback?state=test&code=ok#Intent;scheme=https;package=io.monori.app;end",
    );
    url.searchParams.append("state", "dup");
    expect(androidReturn(url, "Android")).toBeUndefined();
    const assign = vi.fn();
    vi.stubGlobal("location", {
        href: "https://example.org/oidc/callback?state=test&code=ok",
        pathname: "/oidc/callback",
        assign,
    });
    render(<SsoCallback />);
    const open = await screen.findByRole("button", { name: "Open Monori" });
    expect(assign).not.toHaveBeenCalled();
    fireEvent.click(open);
    expect(assign).toHaveBeenCalledWith(
        "intent://example.org/oidc/callback?state=test&code=ok#Intent;scheme=https;package=io.monori.app;end",
    );
    expect(request).not.toHaveBeenCalled();
});

async function retryBlockedReturn(variant: string, pkg: string) {
    const state = `monori-${variant}.random`;
    const assign = vi.fn(() => {
        if (assign.mock.calls.length === 1) throw new Error("blocked");
    });
    vi.stubGlobal("navigator", { userAgent: "Android" });
    vi.stubGlobal("location", {
        href: `https://example.org/oidc/callback?state=${state}&code=ok&access_token=no`,
        pathname: "/oidc/callback",
        assign,
    });
    sessionStorage.setItem("monori_oidc_transaction", "other");
    render(<SsoCallback />, { reactStrictMode: true });
    const button = await screen.findByRole("button", { name: "Open Monori" });
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(
        `intent://example.org/oidc/callback?state=${state}&code=ok#Intent;scheme=https;package=${pkg};end`,
    );
    fireEvent.click(button);
    expect(assign).toHaveBeenCalledTimes(2);
    expect(sessionStorage.getItem("monori_oidc_transaction")).toBe("other");
}

it("routes debug once and keeps manual retry when blocked", async () => {
    await retryBlockedReturn("debug", "io.monori.app.debug");
});

it("routes release once and keeps manual retry when blocked", async () => {
    await retryBlockedReturn("app", "io.monori.app");
});

it("rejects extra characters before a native state", () => {
    expect(nativeState("xmonori-app.random")).toBe(false);
});

it("rejects extra punctuation after a native state", () => {
    expect(nativeState("monori-debug.random!")).toBe(false);
});

it("reports a native callback missing its authorization code", async () => {
    vi.stubGlobal("navigator", { userAgent: "Android" });
    vi.stubGlobal("location", {
        href: "https://example.org/oidc/callback?state=monori-app.random",
        pathname: "/oidc/callback",
    });
    render(<SsoCallback />);
    expect(
        await screen.findByText("Return to Monori and try signing in again."),
    ).toBeInTheDocument();
});
