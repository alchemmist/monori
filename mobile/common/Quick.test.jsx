// After make mfk-web: cd mobile && ../web/node_modules/.bin/vitest run --config common/Quick.vitest.config.js
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import React from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { initSync } from "../../web/mfk/mfk_wasm.js";
import { useStore } from "@web/store.ts";
import Quick from "./Quick.jsx";

initSync({ module: readFileSync("../web/mfk/mfk_wasm_bg.wasm") });
const tx = { id: 8, date: "2024-02-29T23:15:00Z", amount: -1, source: "manual", accountId: 1 };
const field = (name) => document.querySelector(`[name=${name}]`);
const change = (name, value) => fireEvent.change(field(name), { target: { value } });
const open = (detail) => fireEvent(window, new CustomEvent("quick", { detail }));
const save = () => fireEvent.submit(document.querySelector("form"));
const submit = () =>
    act(async () => {
        save();
    });
const click = (name) => fireEvent.click(screen.getByText(name));
const body = () => JSON.parse(fetch.mock.calls[0][1].body);
const snapshot = () => useStore.getState().snapshot;

beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
    window.scrollTo = vi.fn();
    HTMLDialogElement.prototype.showModal = function () {
        this.open = true;
    };
    HTMLDialogElement.prototype.close = function () {
        this.open = false;
    };
    useStore.setState({
        snapshot: {
            accounts: [1, 2, 3].map((id) => ({ id, currency: id === 3 ? "USD" : "RUB" })),
            categories: [{ id: 4, name: "Food", groupId: 5 }],
            groups: [{ id: 5, kind: "expense" }],
            transfers: [],
            transactions: [tx],
        },
        load: vi.fn().mockResolvedValue(null),
    });
    render(<Quick />);
});
afterEach(() => {
    cleanup();
    history.replaceState(null, "", "/");
    vi.unstubAllGlobals();
});

it.each([
    ["Expense", "0.01", -1],
    ["Income", "1\u202f234,5", 123450],
    ["Expense", "90\u00a0071 992 547 409.91", -Number.MAX_SAFE_INTEGER],
])("sends exact signed minor units: %s %s", async (mode, amount, expected) => {
    fetch.mockResolvedValue(Response.json({ id: 9 }));
    open(2);
    click(mode);
    change("amount", amount);
    change("date", "2024-02-29");
    await submit();
    expect(body()).toMatchObject({ amount: expected, date: "2024-02-29", accountId: 2 });
    expect(screen.getByRole("status").textContent).toBe("Transaction saved");
});

it("rejects unsafe, signed, incomplete or malformed values without sending", async () => {
    open();
    for (const value of [
        "",
        "0",
        "-1",
        "+1",
        ".1",
        "1,",
        "1.001",
        "1e2",
        "1,2.3",
        "1 23",
        "90071992547409.92",
    ]) {
        change("amount", value);
        await submit();
        expect(screen.getByRole("alert").textContent).toContain("positive amount");
    }
    change("amount", "1");
    field("date").type = "text";
    for (const date of ["2025-02-29", "0000-01-01", "2026-01-01T10:00:00"]) {
        change("date", date);
        await submit();
        expect(screen.getByRole("alert").textContent).toContain("date");
    }
    expect(fetch).not.toHaveBeenCalled();
});

it("does not silently substitute an archived source, category or transfer target", async () => {
    open(1);
    change("amount", "1.01");
    change("category", "4");
    const before = snapshot();
    const update = (patch) =>
        act(() => {
            useStore.setState({ snapshot: { ...before, ...patch } });
        });
    update({ categories: [] });
    await submit();
    expect(screen.getByRole("alert").textContent).toContain("category");
    expect(document.activeElement).toBe(field("category"));
    click("Transfer");
    change("to", "2");
    update({ accounts: before.accounts.map((a) => ({ ...a, archived: a.id === 2 })) });
    await submit();
    expect(screen.getByRole("alert").textContent).toContain("same currency");
    expect(document.activeElement).toBe(field("to"));
    update({ accounts: before.accounts.slice(1) });
    await submit();
    expect(screen.getByRole("alert").textContent).toContain("active account");
    expect(document.activeElement).toBe(field("account"));
    expect(fetch).not.toHaveBeenCalled();
});

it("refuses a cross-currency transfer even when the target changes during submit", async () => {
    open();
    change("amount", "2.50");
    click("Transfer");
    change("to", "2");
    await act(async () => {
        save();
        const accounts = snapshot().accounts.map((a) =>
            a.id === 2 ? { ...a, currency: "USD" } : a,
        );
        useStore.setState({ snapshot: { ...snapshot(), accounts } });
    });
    expect(fetch).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toContain("same currency");
});

it("announces the correct dialog name for creation and editing", () => {
    open();
    expect(screen.getByRole("dialog", { name: "Add transaction" })).toBeTruthy();
    click("Cancel");
    open({ edit: tx });
    expect(screen.getByRole("dialog", { name: "Edit transaction" })).toBeTruthy();
});

it("checks the latest ledger after yielding to kernel initialization", async () => {
    open({ edit: tx });
    await act(async () => {
        save();
        useStore.setState({ snapshot: { ...snapshot(), transactions: [{ ...tx, amount: -2 }] } });
    });
    expect(fetch).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toContain("changed");
});

it("locks before the first await and cannot be cancelled or retargeted mid-write", async () => {
    const request = Promise.withResolvers();
    fetch.mockReturnValue(request.promise);
    open();
    change("amount", "2");
    await act(async () => {
        save();
        save();
    });
    expect(screen.getByText("Save").disabled).toBe(true);
    fireEvent(document.querySelector("dialog"), new Event("cancel", { cancelable: true }));
    open({ edit: tx });
    expect(screen.getByText("New transaction")).toBeTruthy();
    await submit();
    await act(async () => {
        request.resolve(Response.json({ id: 9 }));
    });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(snapshot().transactions).toHaveLength(2);
});

it.each([400, 409, 422])(
    "allows correction only after a definite rejection (%i)",
    async (status) => {
        fetch
            .mockResolvedValueOnce(new Response("{}", { status }))
            .mockResolvedValueOnce(Response.json({ id: 9 }));
        open();
        change("amount", "1.00");
        await submit();
        expect(screen.getByText("Save").disabled).toBe(false);
        change("amount", "2.00");
        await submit();
        expect(fetch).toHaveBeenCalledTimes(2);
        expect(screen.getByRole("status").textContent).toBe("Transaction saved");
    },
);

it("rejects an incomplete transaction form without sending", async () => {
    open();
    change("amount", "1");
    field("description").removeAttribute("name");
    await submit();
    expect(screen.getByRole("alert").textContent).toBe("Could not complete the request.");
    expect(fetch).not.toHaveBeenCalled();
});

it.each([408, 429, 503, 200, null])(
    "does not offer a blind retry after an ambiguous response (%s)",
    async (status) => {
        if (status) fetch.mockResolvedValue(new Response("{}", { status }));
        else fetch.mockRejectedValue(new Error("lost response"));
        open();
        change("amount", "0.01");
        await submit();
        expect(screen.getByRole("alert").textContent).toContain("Save not confirmed");
        expect(screen.getByText("Save").disabled).toBe(true);
        await submit();
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(useStore.getState().load).toHaveBeenCalledTimes(1);
        click("Close");
        expect(screen.queryByRole("status")).toBeNull();
    },
);

it.each(["edit", "transfer"])(
    "does not replay a %s with no valid acknowledgement",
    async (kind) => {
        fetch.mockResolvedValue(Response.json({ ok: false }));
        if (kind === "edit") open({ edit: tx });
        else {
            open();
            change("amount", "1");
            click("Transfer");
            change("to", "2");
        }
        await submit();
        expect(screen.getByRole("alert").textContent).toContain("Save not confirmed");
        await submit();
        expect(fetch).toHaveBeenCalledTimes(1);
    },
);

it("does not turn a failed refresh into a failed patch or resend the original timestamp", async () => {
    fetch.mockResolvedValue(Response.json({ ok: true }));
    useStore.getState().load.mockRejectedValue(new Error("offline"));
    open({ edit: tx });
    await submit();
    expect(fetch.mock.calls[0][0]).toBe("/api/transactions/8");
    expect(body()).toMatchObject({ amount: -1, categoryId: 0 });
    expect(body()).not.toHaveProperty("date");
    expect(screen.getByRole("alert").textContent).toContain("Transaction saved.");
    await submit();
    expect(fetch).toHaveBeenCalledTimes(1);
});

it("blocks a stale comment edit across close and reopen, then requires a fresh draft", async () => {
    const load = useStore.getState().load;
    load.mockImplementationOnce(useStore.getInitialState().load).mockResolvedValueOnce("offline");
    fetch
        .mockResolvedValueOnce(Response.json({ ok: true }))
        .mockRejectedValueOnce(new Error("offline"));
    open({ edit: tx });
    change("amount", "2.50");
    await submit();
    expect(body().amount).toBe(-250);
    expect(fetch.mock.calls[0][1].method).toBe("PATCH");
    expect(fetch.mock.calls[1][0]).toBe("/api/snapshot?light=1");
    click("Close");
    open({ edit: tx });
    expect(screen.getByText("Save").disabled).toBe(true);
    change("comment", "note");
    await submit();
    await act(async () => click("Refresh"));
    expect(screen.getByRole("alert").textContent).toContain("Refresh failed");
    await submit();
    expect(fetch).toHaveBeenCalledTimes(2);

    const latest = { ...tx, amount: -250 };
    load.mockImplementationOnce(async () => {
        useStore.setState({ snapshot: { ...snapshot(), transactions: [latest] } });
        return null;
    });
    await act(async () => click("Refresh"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
    open({ edit: latest });
    change("comment", "note");
    fetch.mockResolvedValueOnce(Response.json({ ok: true }));
    await submit();
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toMatchObject({
        amount: -250,
        comment: "note",
    });
});

it("keeps an ambiguous transfer locked across delayed and failed reads without replay", async () => {
    const first = Promise.withResolvers();
    const retry = Promise.withResolvers();
    const load = useStore.getState().load;
    load.mockReturnValueOnce(first.promise).mockReturnValueOnce(retry.promise);
    fetch.mockRejectedValueOnce(new Error("lost response"));
    open();
    change("amount", "1");
    click("Transfer");
    change("to", "2");
    await submit();
    click("Close");
    open();
    expect(screen.getByText("Refreshing…").disabled).toBe(true);
    expect(screen.getByText("Transfer").disabled).toBe(true);
    await submit();
    await act(async () => first.resolve("offline"));
    click("Close");
    open();
    expect(screen.getByRole("alert").textContent).toContain("Save not confirmed");
    click("Refresh");
    click("Close");
    open();
    await submit();
    expect(screen.getByText("Save").disabled).toBe(true);
    await act(async () => retry.resolve(null));
    expect(screen.getByRole("alert").textContent).toContain("Check Transactions");
    await submit();
    click("Close");
    expect(screen.queryByRole("status")).toBeNull();
    open();
    expect(screen.getByText("Transfer").disabled).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(load).toHaveBeenCalledTimes(2);
});

it("keeps a confirmed transfer locked when load returns an error string", async () => {
    fetch.mockResolvedValue(Response.json({ transfer_id: "pair" }));
    useStore.getState().load.mockResolvedValue("offline");
    open();
    change("amount", "0,01");
    click("Transfer");
    change("to", "2");
    change("date", "2024-02-29");
    await submit();
    expect(body()).toEqual({
        fromAccountId: 1,
        toAccountId: 2,
        amount: 1,
        date: "2024-02-29T12:00:00",
        comment: "",
    });
    expect(screen.getByRole("alert").textContent).toContain("Transaction saved.");
    await submit();
    expect(fetch).toHaveBeenCalledTimes(1);
});

it("uses only local actions for demo edits and transfers", async () => {
    history.replaceState(null, "", "/demo/dashboard");
    open({ edit: tx });
    change("amount", "2.01");
    await submit();
    expect(snapshot().transactions[0]).toMatchObject({ amount: -201, date: tx.date });
    open();
    change("amount", "0.01");
    click("Transfer");
    change("to", "2");
    await submit();
    expect(
        snapshot()
            .transactions.slice(1)
            .map((t) => t.amount),
    ).toEqual([-1, 1]);
    expect(fetch).not.toHaveBeenCalled();
});

it("requires confirmation and sends a single DELETE", async () => {
    fetch.mockResolvedValue(Response.json({ ok: true }));
    open({ edit: tx });
    click("Delete transaction");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(fetch).not.toHaveBeenCalled();
    click("Delete transaction");
    await act(async () => {
        click("Delete");
    });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][1].method).toBe("DELETE");
    expect(snapshot().transactions).toHaveLength(0);
});

it("does not delete a transaction changed after confirmation opened", async () => {
    open({ edit: tx });
    click("Delete transaction");
    act(() =>
        useStore.setState({ snapshot: { ...snapshot(), transactions: [{ ...tx, amount: -55 }] } }),
    );
    await act(async () => {
        click("Delete");
    });
    expect(fetch).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toContain("transaction changed");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Save" }).disabled).toBe(false);
});

it("reconciles an unacknowledged DELETE without submitting again", async () => {
    fetch.mockRejectedValue(new Error("offline"));
    open({ edit: tx });
    click("Delete transaction");
    await act(async () => {
        click("Delete");
    });
    expect(screen.getByRole("alert").textContent).toContain("Deletion not confirmed");
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(useStore.getState().load).toHaveBeenCalledTimes(1);
});
