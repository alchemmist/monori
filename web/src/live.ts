import { z } from "zod";
import type { Snapshot } from "./types.js";

export const cursors = new WeakMap<Snapshot, string>();
const change = z.object({ cursor: z.string(), refresh: z.boolean() });
let tab = "";
let pending = 0;
let writes = 0;

export function sendWrite(url: string, opts: RequestInit, headers: Record<string, string>) {
    if (tab) headers["X-Monori-Tab"] = tab;
    writes++;
    pending++;
    return fetch(url, { ...opts, headers }).finally(() => pending--);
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
    const source = (tab = crypto.getRandomValues(new Uint32Array(4)).join("-"));
    async function listen() {
        let retry = 1000;
        while (active()) {
            if (hidden()) {
                await wait(1000);
                continue;
            }
            try {
                const response = await fetch(`/api/changes?since=${encodeURIComponent(cursor)}`, {
                    headers: { Authorization: `Bearer ${token}`, "X-Monori-Tab": source },
                    signal,
                    cache: "no-store",
                });
                if (response.status === 401 || response.status === 403) return;
                if (!response.ok) throw new Error(response.statusText);
                const next = change.parse(await response.json());
                if (next.refresh) {
                    await wait(200);
                    while (active() && (pending || hidden())) await wait(500);
                    if (!active()) return;
                    const version = writes;
                    if (!(await refresh(() => active() && version === writes))) {
                        await wait(500);
                        continue;
                    }
                }
                cursor = next.cursor;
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
        if (tab === source) tab = "";
    };
}
