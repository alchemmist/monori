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
const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export function watchChanges(
    cursor: string,
    refresh: (current: () => boolean) => Promise<boolean>,
) {
    const token = localStorage.getItem("monori_token");
    const controller = new AbortController();
    const { signal } = controller;
    const active = () => !signal.aborted && token === localStorage.getItem("monori_token");

    async function listen() {
        let reconciled = uncertain;
        let dirty = false;
        let retry = 1000;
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
                    const response = await fetch(
                        `/api/changes?since=${encodeURIComponent(cursor)}`,
                        {
                            headers: { Authorization: `Bearer ${token}`, "X-Monori-Tab": tab },
                            signal,
                            cache: "no-store",
                        },
                    );
                    if (response.status === 401 || response.status === 403) return;
                    if (!response.ok) throw new Error(response.statusText);
                    const next = change.parse(await response.json());
                    cursor = next.cursor;
                    dirty = next.refresh || reconciled !== uncertain;
                    if (dirty) await wait(200);
                }
                if (dirty) {
                    if (hidden()) continue;
                    while (active() && pending) await wait(500);
                    if (!active()) return;
                    const version = writes;
                    if (!(await refresh(() => active() && version === writes))) {
                        await wait(retry);
                        retry = Math.min(30000, retry * 2);
                        continue;
                    }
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
