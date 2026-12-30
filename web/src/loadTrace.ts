import { sessionToken } from "./demo/session.js";
// Correlate only the initial signed-in load. No persistent or cross-login identifier.
const limit = 120_000;
let parent: string | null = null;
let reported = false;
let session: string | null = null;
export const durations = { wasm: 0, grid: 0, fetch: 0 };

export function endLoad() {
    session = null;
    parent = null;
}

export function beginLoad(response: Response, token: string) {
    session = sessionToken();
    if (location.pathname !== "/budget" && location.pathname !== "/") reported = true;
    parent = response.ok && session === token ? response.headers.get("X-Monori-Parent") : null;
}

export function traceRead(url: string, headers: Record<string, string>) {
    if (
        parent !== null &&
        performance.now() < limit &&
        headers["Authorization"] === `Bearer ${session}` &&
        /^\/api\/(budgets\/view|snapshot|transactions)(\?|$)/.test(url)
    )
        headers["traceparent"] = parent;
}

export function reportBudget() {
    if (parent === null || reported || !durations.fetch) return;
    const traceparent = parent;
    requestAnimationFrame(() =>
        requestAnimationFrame(() => {
            const token = sessionToken();
            const paint = Math.round(performance.now());
            if (
                token === null ||
                token !== session ||
                parent !== traceparent ||
                reported ||
                paint > limit
            )
                return;
            reported = true;
            const { wasm, grid, fetch: elapsed } = durations;
            void fetch(
                `/api/performance/budget?paint=${paint}&wasm=${Math.round(wasm)}&grid=${Math.round(grid)}&fetch=${Math.round(elapsed)}`,
                { method: "POST", headers: { Authorization: `Bearer ${token}`, traceparent } },
            ).catch(() => undefined);
        }),
    );
}
