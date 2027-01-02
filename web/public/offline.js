// Only a clean launch of the installed app. No API interception, redirects, or replay.
/** @param {Event} event
 * @returns {event is Event & {request: Request, respondWith: (response: Promise<Response>) => void}}
 */
function isFetch(event) {
    return (
        "request" in event &&
        event.request instanceof Request &&
        "respondWith" in event &&
        typeof event.respondWith === "function"
    );
}
self.addEventListener("fetch", (event) => {
    if (!isFetch(event)) return;
    const request = event.request;
    if (
        request.mode !== "navigate" ||
        request.method !== "GET" ||
        request.url !== self.location.origin + "/"
    )
        return;
    event.respondWith(
        fetch(request).catch(
            () =>
                new Response(
                    `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Monori</title><style>body{font:1.1rem system-ui;padding:12vh 8vw;color-scheme:light dark}a{display:inline-block;padding:1rem;border-radius:.6rem}</style><h1>Monori</h1><p>Cannot reach the server. Check your connection and try again.</p><a href="/">Retry</a></html>`,
                    {
                        status: 503,
                        headers: {
                            "Content-Type": "text/html; charset=utf-8",
                            "Cache-Control": "no-store",
                            "Content-Security-Policy":
                                "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'",
                        },
                    },
                ),
        ),
    );
});
