import { DEFAULT_ACCOUNT_COLOR } from "../components/accountIcons.js";
import { api } from "../api.js";
import type { ActionContext } from "./context.js";
import { z } from "zod";
import { balances, number as minor } from "../engine/kernel.js";
import type {
    AccountCreate,
    AccountPatch,
    ReconcileEvent,
    Id,
    Snapshot,
    Transaction,
} from "../types.js";
export interface AccountActions {
    createAccount: (body: AccountCreate) => Promise<Id>;
    patchAccount: (id: Id, patch: AccountPatch) => Promise<void>;
    deleteAccount: (id: Id, reassignTo?: Id | null) => Promise<void>;
    reconcileHistory: (id: Id) => Promise<ReconcileEvent[]>;
    reconcileAccount: (id: Id, actualBalance: number) => Promise<{ delta: number }>;
}

export function createAccountActions({
    get,
    set,
    isDemo,
    requireSnapshot,
    sessionStamp,
    assertCurrentSession,
}: ActionContext): AccountActions {
    return {
        async createAccount(body) {
            const stamp = sessionStamp();
            const id = isDemo()
                ? Math.max(0, ...requireSnapshot(get().snapshot).accounts.map((a) => a.id)) + 1
                : (await api.createAccount(body)).id;
            assertCurrentSession(stamp);
            const snapshot = requireSnapshot(get().snapshot);
            if (snapshot.accounts.some((row) => row.id === id)) return id;
            const accounts = [
                ...snapshot.accounts,
                {
                    id,
                    name: body.name,
                    type: body.type ?? "other",
                    offBudget: body.offBudget ?? false,
                    icon: body.icon ?? "wallet",
                    color: body.color ?? DEFAULT_ACCOUNT_COLOR,
                    iconImage:
                        body.iconImage == null || body.iconImage === "" ? null : body.iconImage,
                    currency: body.currency ?? "RUB",
                    sort: 1e9,
                    archived: false,
                    openingBalance: body.openingBalance ?? 0,
                    openingDate: body.openingDate ?? null,
                },
            ];
            set({ snapshot: { ...snapshot, accounts } });
            return id;
        },

        async patchAccount(id, { currency, ...patch }) {
            const snapshot = requireSnapshot(get().snapshot);
            assertAccountCurrency(snapshot, id, currency);
            if (!isDemo()) await api.patchAccount(id, patch);
            else if (
                patch.offBudget !== undefined &&
                isTracking(snapshot, id) !== patch.offBudget
            ) {
                function validateRefunds() {
                    const transactions = [...snapshot.transactions, ...(get().hiddenTx ?? [])];
                    const txAccounts = new Map<Transaction["refundOfId"], Id>(
                        transactions.map((t) => [t.id, t.accountId]),
                    );
                    for (const refund of transactions) {
                        const purchaseAccount = txAccounts.get(refund.refundOfId);
                        if (purchaseAccount == null || purchaseAccount === refund.accountId)
                            continue;
                        if (purchaseAccount !== id && refund.accountId !== id) continue;
                        const other = purchaseAccount === id ? refund.accountId : purchaseAccount;
                        if (isTracking(snapshot, other) !== patch.offBudget) {
                            throw new Error(
                                "Unlink refunds between accounts before changing budget participation",
                            );
                        }
                    }
                }

                validateRefunds();
            }
            const current = requireSnapshot(get().snapshot);
            const accounts = current.accounts.map((a) => (a.id === id ? { ...a, ...patch } : a));
            set({ snapshot: { ...current, accounts } });
        },

        async deleteAccount(id, reassignTo) {
            const before = requireSnapshot(get().snapshot);
            if (hasAccountHistory(before, get().hiddenTx, id)) {
                if (reassignTo == null)
                    throw new Error("Choose an account for the existing transactions");
                if (isTracking(before, id) !== isTracking(before, reassignTo)) {
                    throw new Error("Cannot reassign transactions across the budget boundary");
                }
                if (isDemo()) {
                    const transactions = [...before.transactions, ...(get().hiddenTx ?? [])];
                    const sourceTransfers = new Set(
                        transactions
                            .filter((t) => t.accountId === id && t.transferId != null)
                            .map((t) => t.transferId),
                    );
                    if (
                        transactions.some(
                            (t) => t.accountId === reassignTo && sourceTransfers.has(t.transferId),
                        )
                    ) {
                        throw new Error("Split transfers between these accounts first");
                    }
                }
            }
            if (!isDemo()) await api.deleteAccount(id, reassignTo);
            const snapshot = requireSnapshot(get().snapshot);
            const reassign = (t: Transaction) =>
                t.accountId === id && reassignTo != null ? { ...t, accountId: reassignTo } : t;
            set({
                hiddenTx: get().hiddenTx?.map(reassign) ?? null,
                snapshot: {
                    ...snapshot,
                    accounts: snapshot.accounts.filter((a) => a.id !== id),
                    transactions: snapshot.transactions.map(reassign),
                },
            });
        },

        async reconcileHistory(id) {
            if (!isDemo()) return api.reconcileHistory(id);
            const snapshot = requireSnapshot(get().snapshot);
            return snapshot.demoReconciles?.[id] ?? [];
        },

        async reconcileAccount(id, actualBalance) {
            if (isDemo()) {
                const snapshot = requireSnapshot(get().snapshot);
                // The sandbox also supports a first adjustment before account setup.
                const ledger = snapshot.accounts.some((a) => a.id === id)
                    ? snapshot
                    : { accounts: [{ id, openingBalance: 0 }], transactions: [] };
                const result = balances(ledger, { [id]: actualBalance })[id];
                const { accepted, delta: adjustment } = z
                    .object({ accepted: z.string(), delta: z.string() })
                    .parse(result);
                const balance = minor(accepted);
                const delta = minor(adjustment);
                let transactions = snapshot.transactions;
                let adjustmentTxId: Id | null = null;
                if (delta !== 0) {
                    const nextId = Math.max(0, ...snapshot.transactions.map((t) => t.id)) + 1;
                    const tx = {
                        id: nextId,
                        date: new Date().toISOString().slice(0, 19),
                        amount: delta,
                        description: "Reconcile adjustment",
                        bankCategory: "",
                        mcc: "",
                        categoryId: null,
                        accountId: id,
                        transferId: null,
                        comment: "",
                        source: "adjustment",
                    };
                    transactions = [...transactions, tx];
                    adjustmentTxId = nextId;
                }
                const history = snapshot.demoReconciles?.[id] ?? [];
                const event = {
                    id: (history[0]?.id ?? 0) + 1,
                    createdAt: new Date().toISOString(),
                    computedBalance: balance,
                    actualBalance,
                    delta,
                    adjustmentTxId,
                };
                set({
                    snapshot: {
                        ...snapshot,
                        transactions,
                        demoReconciles: {
                            ...snapshot.demoReconciles,
                            [id]: [event, ...history].slice(0, 50),
                        },
                    },
                });
                return { delta };
            }
            const res = await api.reconcileAccount(id, actualBalance);
            await get().load();
            return res;
        },
    };
}

function assertAccountCurrency(snapshot: Snapshot, id: Id, currency: AccountPatch["currency"]) {
    if (currency != null && snapshot.accounts.find((a) => a.id === id)?.currency !== currency) {
        throw new Error("Account currency cannot be changed");
    }
}

function hasAccountHistory(snapshot: Snapshot, hidden: Transaction[] | null, id: Id) {
    const belongs = (t: Transaction) => t.accountId === id;
    return snapshot.transactions.some(belongs) || hidden?.some(belongs) === true;
}

export function isTracking(snapshot: Snapshot, id: Id) {
    return snapshot.accounts.some((account) => account.id === id && account.offBudget === true);
}
