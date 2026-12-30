import { z } from "zod";

const sessionSchema = z.object({
    token: z.string().startsWith("demo."),
    writable: z.boolean(),
    asOf: z.iso.date(),
});
const key = "monori.demo.session";
export const demoRoute = () =>
    typeof window !== "undefined" && /^\/demo(?:\/|$)/.test(window.location.pathname);
let active: z.infer<typeof sessionSchema> | undefined;
let pending: Promise<string> | undefined;
export const demoSession = () => (demoRoute() ? active : undefined);

export function sessionToken() {
    if (demoRoute()) return active?.token ?? null;
    return localStorage.getItem("monori_token");
}

async function start() {
    const prior = sessionStorage.getItem(key);
    const headers = new Headers({ "X-Monori-Demo": "1" });
    if (prior != null && prior.startsWith("demo.")) headers.set("Authorization", `Bearer ${prior}`);
    const response = await fetch("/api/auth/demo", {
        method: "POST",
        headers,
        cache: "no-store",
        signal: AbortSignal.timeout(15000),
    });
    if (!response.ok) throw new Error("Cannot start demo session");
    const session = sessionSchema.parse(await response.json());
    sessionStorage.setItem(key, session.token);
    active = session;
    return session.token;
}

export function openDemoSession() {
    pending ??= start().finally(() => {
        pending = undefined;
    });
    return pending;
}
