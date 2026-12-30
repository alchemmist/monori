import { sessionToken } from "./demo/session.js";
import { z } from "zod";
import type { Snapshot } from "./types.js";

export const cursors = new WeakMap<Snapshot, string>();
const change = z.object({ cursor: z.string(), refresh: z.boolean() });
const tab = crypto.getRandomValues(new Uint32Array(4)).join("-");
let pending = 0;
let writes = 0;
let uncertain = 0;

export async function sendWrite(url: string, opts: RequestInit, headers: Record<string, string>) {
    if (headers["Authorization"] != null && url !== "/api/mcp-token") headers["X-Monori-Tab"] = tab;
    writes++;
    pending++;
    try {
        const response = await fetch(url, { ...opts, headers });
        if (!response.ok) uncertain++;
        return response;
    } catch (error) {
        uncertain++;
        throw error;
    } finally {
        pending--;
    }
}

const hidden = () => document.hidden;

export function watchChanges(
    cursor: string,
    refresh: (current: () => boolean) => Promise<boolean>,
) {
    const token = sessionToken();
    const controller = new AbortController();
    const { signal } = controller;
    const wait = (ms: number) =>
        new Promise<void>((resolve) => {
            function done() {
                clearTimeout(timer);
                signal.removeEventListener("abort", done);
                resolve();
            }
            const timer = setTimeout(done, ms);
            if (signal.aborted) done();
            else signal.addEventListener("abort", done, { once: true });
        });
    const active = () => !signal.aborted && token === sessionToken();

    async function listen() {
        let reconciled = uncertain;
        let dirty = false;
        let retry = 1000;
        async function pollChanges() {
            const response = await fetch(`/api/changes?since=${encodeURIComponent(cursor)}`, {
                headers: { Authorization: `Bearer ${token}`, "X-Monori-Tab": tab },
                signal,
                cache: "no-store",
                priority: "low",
            });
            if (response.status === 401 || response.status === 403) return "end";
            if (response.status === 429) {
                await wait(20000);
                return "retry";
            }
            if (!response.ok) throw new Error(response.statusText);
            const next = change.parse(await response.json());
            cursor = next.cursor;
            const changed = next.refresh || reconciled !== uncertain;
            if (changed) await wait(200);
            return changed ? "changed" : "ready";
        }

        while (active()) {
            if (hidden()) {
                await new Promise<void>((resolve) => {
                    const resume = () => {
                        signal.removeEventListener("abort", resume);
                        resolve();
                    };
                    signal.addEventListener("abort", resume);
                    document.addEventListener("visibilitychange", resume, { once: true, signal });
                });
                continue;
            }
            try {
                if (!dirty) {
                    const action = await pollChanges();
                    if (action === "end") return;
                    if (action === "retry") continue;
                    dirty = action === "changed";
                }
                if (dirty) {
                    async function refreshChanges() {
                        while (active() && pending && !hidden()) await wait(500);
                        if (hidden()) return "retry";
                        if (!active()) return "stop";
                        const version = writes;
                        if (!(await refresh(() => active() && version === writes))) {
                            await wait(retry);
                            retry = Math.min(30000, retry * 2);
                            return "retry";
                        }
                        return "ready";
                    }
                    const outcome = await refreshChanges();
                    if (outcome !== "ready") continue;
                }
                reconciled = uncertain;
                dirty = false;
                retry = 1000;
            } catch {
                if (!active()) return;
                await wait(retry);
                retry = Math.min(30000, retry * 2);
            }
        }
    }
    if (token != null && token !== "") void listen();
    return () => {
        controller.abort();
    };
}
