// A browser may follow the IdP redirect itself instead of dispatching the App Link.
// Only native launches mark the random OIDC state. Never accept a package from the URL.
export function nativeState(state: string | null): boolean {
    return /^monori-(debug|app)\.[A-Za-z0-9_-]+$/.test(state ?? "");
}

export function androidReturn(page: URL, userAgent: string): string | undefined {
    const query = page.searchParams;
    if (
        !/\bAndroid\b/i.test(userAgent) ||
        page.protocol !== "https:" ||
        page.port ||
        page.pathname !== "/oidc/callback" ||
        page.hash ||
        query.has("error")
    )
        return;
    const safe = new URLSearchParams();
    for (const key of ["state", "code"]) {
        const values = query.getAll(key);
        const value = values[0];
        if (
            values.length !== 1 ||
            value === undefined ||
            value.trim() === "" ||
            value.length > (key === "state" ? 256 : 8192)
        )
            return;
        safe.set(key, value);
    }
    const app = androidPackage(safe.get("state") ?? "");
    return `intent://${page.hostname}/oidc/callback?${safe.toString()}#Intent;scheme=https;package=${app};end`;
}

function androidPackage(state: string) {
    return nativeState(state) && state.startsWith("monori-debug.")
        ? "io.monori.app.debug"
        : "io.monori.app";
}
