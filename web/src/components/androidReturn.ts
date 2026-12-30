// A browser may follow the IdP redirect itself instead of dispatching the App Link.
// Only a user gesture can launch the explicit Android intent. Never forward extras.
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
    return `intent://${page.hostname}/oidc/callback?${safe.toString()}#Intent;scheme=https;package=io.monori.app;end`;
}
