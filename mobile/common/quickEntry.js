import { api, ApiConflict } from "@web/api.ts";
import { invalidateWarmedLedger } from "@web/store/paging.ts";
import { parseExactRub } from "@web/format.ts";

// parseExactRub also accepts unfinished editor text and removes arbitrary whitespace.
// Only pass complete, unsigned amounts to the kernel; the mode owns the sign.
const amountPattern = /^(?:\d+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?:[.,]\d{1,2})?$/;

function calendarDay(text) {
    if (!/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(text)) return false;
    const day = new Date(`${text}T00:00:00Z`);
    return Number.isFinite(day.getTime()) && day.toISOString().slice(0, 10) === text;
}

function validId(id) {
    return Number.isSafeInteger(id) && id > 0;
}

function active(rows, value) {
    return rows.find((row) => validId(row.id) && String(row.id) === value && !row.archived);
}

export function categoryFits(groups, category, mode) {
    const kind = groups.find((g) => g.id === category.groupId)?.kind;
    return mode === "Income" ? kind === "income" : kind === "expense" || kind === "goal";
}

export function prepareEntry(snapshot, data, { mode, source, target, category, editing }) {
    const text = data.get("amount")?.trim();
    const amount = amountPattern.test(text) ? parseExactRub(text) : null;
    if (!Number.isSafeInteger(amount) || amount <= 0)
        return { error: "Enter a positive amount with up to two decimals.", field: "amount" };
    const date = data.get("date");
    if (!calendarDay(date))
        return { error: "Could not save. Check the amount, account and date.", field: "date" };
    const account = active(snapshot.accounts, data.get("account"));
    if (
        !account ||
        account.id !== source?.id ||
        !account.currency ||
        account.currency !== source.currency
    )
        return { error: "Select an active account.", field: "account" };
    const comment = data.get("comment");
    if (mode === "Transfer") {
        const to = active(snapshot.accounts, data.get("to"));
        if (
            editing ||
            !to ||
            to.id === account.id ||
            to.currency !== account.currency ||
            String(to.id) !== target
        )
            return { error: "Select two accounts in the same currency.", field: "to" };
        return {
            body: {
                fromAccountId: account.id,
                toAccountId: to.id,
                date: `${date}T12:00:00`,
                amount,
                comment,
            },
        };
    }
    const selected = active(snapshot.categories, category);
    if (
        category !== data.get("category") ||
        (category && (!selected || !categoryFits(snapshot.groups, selected, mode)))
    )
        return { error: "Select a category for this transaction type.", field: "category" };
    const description = data.get("description");
    if (typeof description !== "string")
        return { error: "Could not complete the request.", field: "description" };
    const body = {
        accountId: account.id,
        amount: mode === "Income" ? amount : -amount,
        categoryId: selected?.id ?? null,
        date,
        description: description.trim(),
        comment,
    };
    if (editing) {
        const latest = snapshot.transactions.find((tx) => tx.id === editing.id);
        if (
            !validId(editing.id) ||
            !Number.isSafeInteger(editing.amount) ||
            editing.source !== "manual" ||
            editing.transferId ||
            editing.refundOfId ||
            editing.splits?.length ||
            editing.refundIds?.length ||
            JSON.stringify(latest) !== JSON.stringify(editing)
        )
            return { error: "This transaction changed. Reopen it before editing." };
        if (date === editing.date.slice(0, 10)) delete body.date;
    }
    return { body };
}

export async function refreshLedger(state) {
    try {
        // A pre-write budget prefetch is not evidence about the attempted write.
        invalidateWarmedLedger();
        return (await state.load({ preserveView: true })) === null;
    } catch {
        return false;
    }
}

export async function writeEntry(state, body, { editing, transfer, demo }) {
    try {
        if (editing) {
            if (demo) await state.updateTransaction(editing.id, body);
            else {
                const result = await api.patchTx(editing.id, {
                    ...body,
                    categoryId: body.categoryId ?? 0,
                });
                if (!result.ok) throw new Error("Unconfirmed patch");
            }
        } else if (transfer) {
            // The store's network action folds the follow-up read into the write.
            if (demo) await state.createTransfer(body);
            else await api.createTransfer(body);
        } else await state.addTransaction(body);
    } catch (error) {
        // 409 is a distinct API error. A timeout (including 408), invalid response or
        // transport failure is NOT a rejection: a new submission would have a different identity.
        if (
            demo ||
            error instanceof ApiConflict ||
            [400, 401, 403, 404, 422].includes(error?.cause)
        )
            return "rejected";
        // Quick owns the recovery read so the next dialog cannot race it.
        return "unconfirmed";
    }
    if (!demo && (editing || transfer) && !(await refreshLedger(state))) return "stale";
    return "saved";
}
