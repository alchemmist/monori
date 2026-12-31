import { native } from "./bridge.js";
import { isDemo, useStore } from "@web/store.ts";
import { t } from "../../common/labels.js";

let state = { phase: "idle" };
const listeners = new Set();
function patch(change) {
    state = { ...state, ...change };
    for (const listener of listeners) listener();
}
export const current = () => state;
export function subscribe(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
}
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const request = (op, args = {}) => native("update", { op, ...args });
let started = false;
export async function dailyUpdate() {
    if (started || isDemo()) return;
    started = true;
    await run("daily");
}
export async function loadVersion() {
    try {
        const before = state;
        const { version, auto, last } = await request("status");
        patch({ version });
        if (isDemo()) return;
        if (before.auto === state.auto) patch({ auto });
        if (before.last === state.last) patch({ last });
    } catch {
        patch({ issue: "unavailable" });
    }
}
async function preview(op) {
    if (op === "check") {
        await wait(700);
        return {
            available: "0.4.0",
            size: 24800000,
            notes: t("A new notification bell and a more compact demo badge."),
        };
    }
    if (op === "download") {
        for (let progress = 5; progress <= 100; progress += 5) {
            await wait(115);
            patch({ progress });
        }
    }
    return {};
}
export async function run(op) {
    if (state.busy) return;
    const demo = isDemo();
    const enabled = !state.auto;
    patch({ busy: op, issue: null, progress: 0 });
    let timer;
    try {
        if (op === "download" && !demo)
            timer = setInterval(async () => {
                const status = await request("status").catch(() => null);
                if (timer !== undefined && status?.progress >= state.progress)
                    patch({ progress: status.progress });
            }, 350);
        const result = demo
            ? await preview(op)
            : await request(op, { version: state.available, enabled });
        if (result.issue) {
            if (op !== "daily") patch({ issue: result.issue, phase: "idle" });
            return;
        }
        if (op === "auto") patch({ auto: enabled });
        else if (op === "download") patch({ phase: "ready" });
        else if (op === "install")
            patch({ phase: demo ? "done" : result.permission ? "permission" : "ready" });
        else if (result.available) {
            patch({ ...result, phase: "available" });
            if (op === "daily")
                useStore.getState().notify({
                    title: `${t("Update available")} · ${result.available}`,
                    content: t("Open Settings to download the update."),
                });
        } else if (op === "check") patch({ phase: "current", last: result.last });
        else if (op === "daily") patch({ last: result.last });
    } catch {
        if (op !== "daily") patch({ issue: "unavailable" });
    } finally {
        clearInterval(timer);
        timer = undefined;
        patch({ busy: null });
    }
}
