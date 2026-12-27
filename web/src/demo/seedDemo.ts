import { api } from "../api.js";
import { importDate, replayLinks } from "./replayLinks.js";
import { demoSnapshot, datasetRef } from "./demoData.js";
import type { Account, Id, Transaction, TransactionPage } from "../types.js";

const seedAccountRef = (id: Id) => `${datasetRef}:${id}`;

function uniqueDemoName(accounts: Array<Pick<Account, "name">>, name: string) {
    const names = new Set(accounts.map((a) => a.name));
    if (!names.has(name)) return name;
    for (let n = 2; ; n += 1) {
        const candidate = `${name} (Demo ${n})`;
        if (!names.has(candidate)) return candidate;
    }
}

async function allPages(fetchPage: (offset: number) => Promise<TransactionPage>) {
    const rows: Transaction[] = [];
    for (;;) {
        const page = await fetchPage(rows.length);
        rows.push(...page.rows);
        if (rows.length >= page.total || page.rows.length === 0) return rows;
    }
}

async function allTransactions() {
    const [visible, hidden] = await Promise.all([
        allPages((offset) => api.transactions({ limit: 1000, offset })),
        allPages((offset) => api.hiddenTx(offset)),
    ]);
    return [...visible, ...hidden];
}

/**
 * Replay the bundled /demo dataset into the signed-in account through the
 * regular API. Accounts are marked in their bank reference so retries can
 * reuse only accounts created by this flow; transactions use import hashes.
 */
export async function seedDemoData() {
    // Always start from the server's current state. A previous attempt can
    // have created accounts before failing later in the import.
    const snapshot = await api.snapshot({ light: true });
    // The original dataset used different amounts and dates, so its import
    // hashes cannot deduplicate a retry against the expanded dataset.
    if (
        snapshot.accounts.some(
            (a) =>
                a.bankRef != null &&
                a.bankRef.startsWith("monori-demo:") &&
                !a.bankRef.startsWith(`${datasetRef}:`),
        )
    ) {
        throw new Error(
            "An older demo dataset is present. Use /demo to explore the new data without duplicating transactions.",
        );
    }
    // A terminal marker makes a later explicit click a no-op, even after edits.
    const completed = `${datasetRef}:complete`;
    if (snapshot.accounts.some((a) => a.bankRef === completed))
        return { imported: 0, skipped: 0, transfers: 0 };
    const accId = new Map<Id, Id>();
    const accBySeedRef = new Map(snapshot.accounts.map((a) => [a.bankRef, a]));
    const resuming = demoSnapshot.accounts.some((a) => accBySeedRef.has(seedAccountRef(a.id)));
    if (
        !resuming &&
        demoSnapshot.groups.some((g) =>
            snapshot.groups.some((saved) => saved.name === `Demo · ${g.name}`),
        )
    ) {
        throw new Error("A demo group name is already in use. Rename the group before importing.");
    }
    const archive: Id[] = [];
    for (const a of demoSnapshot.accounts) {
        const bankRef = seedAccountRef(a.id);
        const props = {
            type: a.type,
            icon: a.icon,
            color: a.color,
            currency: a.currency,
            offBudget: a.offBudget ?? false,
            ...(a.openingBalance === undefined ? {} : { openingBalance: a.openingBalance }),
            ...(a.openingDate === undefined ? {} : { openingDate: a.openingDate }),
            bankRef,
        };
        const existing = accBySeedRef.get(bankRef);
        if (existing) {
            accId.set(a.id, existing.id);
            if (a.archived && !existing.archived) archive.push(existing.id);
        } else {
            const name = uniqueDemoName(snapshot.accounts, a.name);
            const id = (await api.createAccount({ name, ...props })).id;
            accId.set(a.id, id);
            if (a.archived) archive.push(id);
            snapshot.accounts.push({ ...a, id, name, bankRef });
        }
    }

    const grpId = new Map<Id, Id>();
    for (const g of demoSnapshot.groups) {
        const name = `Demo · ${g.name}`;
        const found = snapshot.groups.find((group) => group.name === name && group.kind === g.kind);
        grpId.set(g.id, found?.id ?? (await api.createGroup({ name, kind: g.kind })).id);
    }
    const catId = new Map<Id, Id>();
    const archiveGoals: Id[] = [];
    for (const c of demoSnapshot.categories) {
        const groupId = grpId.get(c.groupId)!;
        const found = snapshot.categories.find(
            (cat) => cat.name === c.name && cat.groupId === groupId,
        );
        if (found) {
            if (c.goalStatus === "archived" && !found.archived) archiveGoals.push(found.id);
            if (c.goalStatus === "achieved" && found.goalStatus !== "achieved")
                await api.patchCategory(found.id, { goalStatus: "achieved" });
            catId.set(c.id, found.id);
            continue;
        }
        const { id } = await api.createCategory({
            name: c.name,
            groupId,
            keywords: c.keywords,
            ...(c.goalTarget != null
                ? { goalTarget: c.goalTarget, goalTargetDate: c.goalTargetDate ?? null }
                : {}),
        });
        catId.set(c.id, id);
        if (c.goalStatus === "achieved") await api.patchCategory(id, { goalStatus: "achieved" });
        if (c.goalStatus === "archived") archiveGoals.push(id);
    }
    const cells = demoSnapshot.budgets
        .map((b) => ({ ...b, categoryId: catId.get(b.categoryId)! }))
        .filter(
            (b) =>
                !snapshot.budgets.some(
                    (c) =>
                        c.categoryId === b.categoryId && c.year === b.year && c.month === b.month,
                ),
        );
    if (cells.length) await api.bulkBudgets(cells);

    let imported = 0;
    let skipped = 0;
    for (const a of demoSnapshot.accounts) {
        if (accBySeedRef.get(seedAccountRef(a.id))?.archived === true) continue;
        const rows = demoSnapshot.transactions
            .filter((t) => t.accountId === a.id && t.transferId == null)
            .map((t) => ({
                date: importDate(t.date),
                amount: t.amount,
                currency: a.currency,
                description: t.description,
                bankCategory: t.bankCategory,
                mcc: t.mcc ?? "",
                categoryId:
                    t.refundOfId != null || t.categoryId == null
                        ? null
                        : (catId.get(t.categoryId) ?? null),
                accountId: accId.get(a.id) ?? null,
            }));
        if (!rows.length) continue;
        const res = await api.importCommit(rows, accId.get(a.id) ?? null);
        imported += res.inserted ?? 0;
        skipped += res.skipped ?? 0;
    }

    // Transfer pairs do not use import hashes. Match every pair independently
    // so a retry repairs a partial run without duplicating completed transfers.
    let transfers = 0;
    const transferPairs = new Map<string, { out?: Transaction; inn?: Transaction }>();
    for (const tx of demoSnapshot.transactions) {
        if (tx.transferId == null || tx.transferId === "") continue;
        const pair = transferPairs.get(tx.transferId) ?? {};
        pair[tx.amount < 0 ? "out" : "inn"] = tx;
        transferPairs.set(tx.transferId, pair);
    }
    const existing = await allTransactions();
    await replayLinks(existing, accId, catId);
    for (const { out, inn } of transferPairs.values()) {
        if (out == null || inn == null) continue;
        const fromAccountId = accId.get(out.accountId);
        const toAccountId = accId.get(inn.accountId);
        if (fromAccountId == null || toAccountId == null) continue;
        const exists = existing.some((t) => {
            if (!(
                t.transferId != null &&
                t.transferId !== "" &&
                t.accountId === fromAccountId &&
                t.amount === -inn.amount &&
                t.date.slice(0, 10) === out.date &&
                t.comment === out.comment
            ))
                return false;
            return existing.some(
                (other) =>
                    other.transferId === t.transferId &&
                    other.accountId === toAccountId &&
                    other.amount === inn.amount,
            );
        });
        if (!exists) {
            await api.createTransfer({
                fromAccountId,
                toAccountId,
                amount: inn.amount,
                date: `${inn.date}T12:00:00`,
                comment: out.comment,
            });
            transfers += 1;
        }
    }

    for (const id of archiveGoals) await api.archiveGoal(id);
    for (const id of archive) await api.patchAccount(id, { archived: true });
    await api.patchAccount(accId.get(demoSnapshot.accounts[0]!.id)!, { bankRef: completed });
    return { imported, skipped, transfers };
}
