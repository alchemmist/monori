import type { StoreState } from "../store.js";
import type { ActionContext } from "./context.js";
import { api } from "../api.js";
import type { Id, ImportResult, ImportRow, SyncResult } from "../types.js";
export interface ConnectionActions {
    commitImport: (rows: ImportRow[]) => Promise<ImportResult>;
    createConnection: (body: {
        payLoginId?: Id;
        bank: string;
        kind: string;
        credentials: Record<string, string>;
    }) => Promise<{ id: Id }>;
    updateCredentials: typeof api.updateCredentials;
    deleteConnection: (id: Id) => Promise<void>;
    backgroundSync: typeof api.backgroundSync;
    syncConnection: typeof api.syncConnection;
    submitConnectionSms: (id: Id, code: string, challengeId?: string) => Promise<SyncResult>;
    cancelConnectionSync: (id: Id, runId?: string) => Promise<void>;
}
async function refreshBankView({ load, notify }: StoreState) {
    const error = await load({ preserveView: true });
    if (error !== null) {
        notify({
            title: "Bank request succeeded, but refresh failed",
            theme: "warning",
            content: `${error} Reload the page to refresh transactions and balances.`,
        });
    }
}

export function createConnectionActions({
    get,
    isDemo,
}: Pick<ActionContext, "get" | "isDemo">): ConnectionActions {
    return {
        async commitImport(rows) {
            if (isDemo()) return { imported: 0, skipped: 0, demo: true };
            const res = await api.importCommit(rows);
            await get().load();
            return res;
        },

        async createConnection(body) {
            if (isDemo()) throw new Error("Bank sync is not available in the demo");
            const conn = await api.createConnection(body);
            await get().load();
            return conn;
        },

        async updateCredentials(id, credentials) {
            if (isDemo()) throw new Error("Bank sync is not available in the demo");
            const conn = await api.updateCredentials(id, credentials);
            await get().load();
            return conn;
        },

        async deleteConnection(id) {
            if (isDemo()) return;
            await api.deleteConnection(id);
            await get().load();
        },

        async backgroundSync(...args) {
            if (isDemo()) throw new Error("Bank sync is not available in the demo");
            const res = await api.backgroundSync(...args);
            if (!("runId" in res) && res.status !== "awaiting_sms") await refreshBankView(get());
            return res;
        },
        async syncConnection(...args) {
            if (isDemo()) throw new Error("Bank sync is not available in the demo");
            const res = await api.syncConnection(...args);
            if (res.status !== "awaiting_sms") await refreshBankView(get());
            return res;
        },

        async submitConnectionSms(...args) {
            if (isDemo()) throw new Error("Bank sync is not available in the demo");
            const res = await api.submitConnectionSms(...args);
            if (res.status !== "awaiting_sms") await refreshBankView(get());
            return res;
        },

        async cancelConnectionSync(...args) {
            if (isDemo()) return;
            await api.cancelConnectionSync(...args);
            await refreshBankView(get());
        },
    };
}
