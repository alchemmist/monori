import { afterEach, beforeEach, expect, it, vi } from "vitest";

const request = vi.fn<typeof fetch>();
let api: typeof import("./api.js").api;
beforeEach(async () => {
    vi.resetModules();
    api = (await import("./api.js")).api;
    vi.stubGlobal("fetch", request.mockReset());
});
afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    localStorage.clear();
});

it("scopes the layout read to one encoded owner and the caller's signal", async () => {
    const layout = { revision: 3, items: [{ i: "a:1", x: 0, y: 0, w: 1, h: 2 }] };
    request.mockResolvedValueOnce(Response.json(layout));
    const { signal } = new AbortController();
    expect(await api.dashboardLayout("a/b&c +", signal)).toEqual(layout);
    expect(request).toHaveBeenCalledWith("/api/dashboard/layout?owner_id=a%2Fb%26c%20%2B", {
        signal,
        headers: {},
    });
});

it("reads rules context without a write and requires all three catalog collections", async () => {
    const context = {
        accounts: [],
        categories: [],
        groups: [{ id: 2, name: "Expenses", sort: 1, kind: "expense" }],
    };
    request.mockResolvedValueOnce(Response.json(context));
    expect(await api.rulesContext()).toEqual(context);
    expect(request).toHaveBeenCalledWith("/api/rules/context", { headers: {} });
    for (const field of Object.keys(context)) {
        request.mockResolvedValueOnce(Response.json({ ...context, [field]: undefined }));
        await expect(api.rulesContext()).rejects.toThrow();
    }
});

it("preserves expected amounts on budget conflicts and returns the persisted bulk count", async () => {
    const cell = { categoryId: 4, year: 2026, month: 12, amount: 3245, expectedAmount: 0 };
    request
        .mockResolvedValueOnce(Response.json({ detail: "changed" }, { status: 409 }))
        .mockResolvedValueOnce(Response.json({ set: 1 }));
    const { ApiConflict } = await import("./api.js");
    await expect(api.putBudget(cell)).rejects.toBeInstanceOf(ApiConflict);
    expect(await api.bulkBudgets([cell])).toEqual({ set: 1 });
    expect(request.mock.calls.map(([url, opts]) => [url, opts?.method, opts?.body])).toEqual([
        ["/api/budgets", "PUT", JSON.stringify(cell)],
        ["/api/budgets/bulk", "POST", JSON.stringify({ cells: [cell] })],
    ]);
});

it("keeps signed minor units and currency across preview, duplicate check and commit", async () => {
    const row = {
        date: "2026-03-01",
        amount: -101,
        currency: "EUR",
        description: "Coffee",
        mcc: "",
        card: "",
        accountId: 8,
        categoryId: null,
        predictedCategoryId: 2,
        comment: "",
        duplicate: false,
        hash: "h",
    };
    const duplicates = { duplicates: [false], predictions: [{ categoryId: 2, comment: "cafe" }] };
    const result = { inserted: 1, skipped: 0, transfersMerged: 0, transfersSuggested: 0 };
    request
        .mockResolvedValueOnce(
            Response.json({ rows: [{ ...row, bank_category: "Food" }], errors: [] }),
        )
        .mockResolvedValueOnce(Response.json(duplicates))
        .mockResolvedValueOnce(Response.json(result));
    const { rows } = await api.importPreview("csv", 8);
    expect(rows).toEqual([{ ...row, bankCategory: "Food" }]);
    expect(await api.importDuplicates(rows)).toEqual(duplicates);
    expect(await api.importCommit(rows, 8)).toEqual(result);
    expect(request.mock.calls.map(([, opts]) => opts?.body)).toEqual([
        JSON.stringify({ text: "csv", accountId: 8 }),
        JSON.stringify({ rows }),
        JSON.stringify({ rows, accountId: 8 }),
    ]);
});

it("uploads the workbook without opting into remembered mappings and maps row errors", async () => {
    const file = new File(["sheet"], "history.xlsx");
    const totals = {
        groupsCreated: 0,
        categoriesCreated: 0,
        inserted: 0,
        skipped: 1,
        batches: [],
        budgetsWritten: 0,
        budgetsSkipped: 0,
        warnings: [],
        cardTailsBound: 0,
    };
    request.mockResolvedValueOnce(
        Response.json({ ...totals, errors: [{ row: 7, error: "missing date" }] }),
    );
    expect(await api.workbookCommit(file, { cash: 3 }, "skip")).toEqual({
        ...totals,
        errors: [{ line: 7, error: "missing date" }],
    });
    const form = request.mock.calls[0]?.[1]?.body;
    if (!(form instanceof FormData)) throw new Error("Expected multipart upload");
    expect(form.get("file")).toBe(file);
    expect(form.get("remember")).toBe("false");
});

const user = {
    id: 8,
    email: "a@example.org",
    createdAt: "2026-01-01",
    isAdmin: false,
    lastLogin: null,
    defaultAccountId: null,
};
it("propagates the authenticated trace only to this session's startup GETs", async () => {
    vi.useFakeTimers();
    request
        .mockResolvedValueOnce(Response.json(user))
        .mockResolvedValueOnce(Response.json(user, { headers: { "X-Monori-Parent": "parent" } }))
        .mockResolvedValueOnce(new Response())
        .mockResolvedValueOnce(Response.json({ ...user, defaultAccountId: 3 }));
    expect(await api.authRegister(user.email, "pw")).toEqual(user);
    localStorage.setItem("monori_token", "active");
    expect(await api.authMe("active")).toEqual(user);
    const { apiFetch } = await import("./apiTransport.js");
    await apiFetch("/api/snapshot", { method: "GET" });
    expect(request.mock.calls[2]?.[1]?.headers).toEqual({
        Authorization: "Bearer active",
        traceparent: "parent",
    });
    expect(await api.authPatchMe({ defaultAccountId: 3 })).toEqual({
        ...user,
        defaultAccountId: 3,
    });
    expect(request.mock.calls[3]?.[1]?.headers).toMatchObject({
        "X-Monori-Tab": expect.any(String),
        Authorization: "Bearer active",
    });
    request.mockResolvedValueOnce(Response.json({ token: "personal" }));
    expect(await api.rotateMcpToken()).toEqual({ token: "personal" });
    expect(request.mock.calls[4]?.[1]?.headers).toEqual({ Authorization: "Bearer active" });
});

it("keeps admin reads, paginated transactions and deletions scoped to the selected user", async () => {
    const detail = {
        user,
        accounts: [],
        recentTransactions: [],
        featureUsage: [],
        recentLogins: [],
    };
    const row = {
        id: 42,
        date: "2026-01-02",
        amount: -455,
        description: "Cafe",
        account: "Cash",
        category: null,
        mcc: "",
        comment: "",
        source: "manual",
    };
    request
        .mockResolvedValueOnce(Response.json(detail))
        .mockResolvedValueOnce(Response.json([row]))
        .mockResolvedValueOnce(Response.json({ deleted: 1 }))
        .mockResolvedValueOnce(Response.json({ ok: true }));
    expect(await api.adminUserDetail(8)).toEqual(detail);
    expect(await api.adminUserTransactions(8, { limit: 20, offset: 40 })).toEqual([row]);
    expect(await api.adminDeleteUserTransactions(8, [42])).toEqual({ deleted: 1 });
    expect(await api.adminDeleteUser(8)).toEqual({ ok: true });
    expect(request.mock.calls.map(([url, opts]) => [url, opts?.method, opts?.body])).toEqual([
        ["/api/admin/users/8", undefined, undefined],
        ["/api/admin/users/8/transactions?limit=20&offset=40", undefined, undefined],
        ["/api/admin/users/8/transactions/delete", "POST", '{"ids":[42]}'],
        ["/api/admin/users/8", "DELETE", undefined],
    ]);
});

it("reports forbidden admin operations with the HTTP status and server reason", async () => {
    request.mockImplementation(async () =>
        Response.json({ detail: "Admin only" }, { status: 403 }),
    );
    for (const call of [
        api.adminOverview,
        api.adminUsers,
        api.adminActivity,
        () => api.adminSql("select 1"),
    ]) {
        await expect(call()).rejects.toMatchObject({ message: "Admin only", cause: 403 });
    }
});

it("returns account ids and signed reconciliation deltas and waits for reorder acknowledgement", async () => {
    request
        .mockResolvedValueOnce(Response.json({ id: 9 }))
        .mockResolvedValueOnce(Response.json({ delta: -101 }))
        .mockResolvedValueOnce(Response.json({ ok: true }));
    expect(await api.createAccount({ name: "Cash", currency: "EUR" })).toEqual({ id: 9 });
    expect(await api.reconcileAccount(9, -101)).toEqual({ delta: -101 });
    await expect(api.reorderAccounts([9, 2])).resolves.toBeUndefined();
    expect(request.mock.calls.map(([, opts]) => opts?.body)).toEqual([
        '{"name":"Cash","currency":"EUR"}',
        '{"actualBalance":-101}',
        '{"ids":[9,2]}',
    ]);
});

it("surfaces catalog conflicts without retrying destructive or ordering changes", async () => {
    const { ApiConflict } = await import("./api.js");
    request.mockImplementation(async () =>
        Response.json({ detail: "Catalog changed" }, { status: 409 }),
    );
    const calls = [
        () => api.patchAccount(9, { archived: true }),
        () => api.deleteAccount(9, 2),
        () => api.createCategory({ name: "Food", groupId: 2 }),
        () => api.patchCategory(5, { groupId: 2 }),
        () => api.archiveGoal(5),
        () => api.mergeCategory(5, 6),
        () => api.reorderCategories([6, 5]),
        () => api.deleteCategory(5),
        () => api.createGroup({ name: "Food", kind: "expense" }),
        () => api.patchGroup(2, { name: "Home" }),
        () => api.reorderGroups([2, 4]),
        () => api.deleteGroup(2),
    ];
    for (const call of calls) await expect(call()).rejects.toBeInstanceOf(ApiConflict);
    expect(request).toHaveBeenCalledTimes(calls.length);
});
