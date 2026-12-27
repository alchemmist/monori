import type { StoreApi } from "zustand";
import type { StoreState } from "../store.js";
import type { Snapshot } from "../types.js";

export interface SessionStamp {
    epoch: object;
    token: string | null;
}
export interface ActionContext {
    get: StoreApi<StoreState>["getState"];
    set: StoreApi<StoreState>["setState"];
    isDemo: () => boolean;
    requireSnapshot: (snapshot: Snapshot | null) => Snapshot;
    sessionStamp: () => SessionStamp;
    assertCurrentSession: (stamp: SessionStamp) => void;
}

export class SessionChangedError extends Error {}

export interface BudgetContext extends ActionContext {
    chainedBudgetOperation: <T>(stamp: SessionStamp, operation: () => Promise<T>) => Promise<T>;
}
