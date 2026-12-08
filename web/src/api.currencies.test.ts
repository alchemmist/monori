import { afterEach, beforeEach, expect, it, vi } from "vitest";

beforeEach(() => {
    vi.resetModules();
});
afterEach(() => {
    vi.unstubAllGlobals();
});

it.each([
    [undefined, "/api/rates"],
    ["", "/api/rates"],
    ["2026-07-01", "/api/rates?day=2026-07-01"],
])("returns the dated rate response (%s)", async (day, expectedUrl) => {
    const response = {
        day: "2026-07-01",
        baseCurrency: "USD",
        currencies: [],
        rates: [{ code: "EUR", rate: 120 }],
    };
    const fetch = vi
        .fn()
        .mockResolvedValue(new Response(JSON.stringify(response), { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    const { api } = await import("./api.js");
    await expect(api.rates(day)).resolves.toEqual(response);
    expect(fetch.mock.calls[0]![0]).toBe(expectedUrl);
});

it("returns the stored quote and repricing counts", async () => {
    const refresh = { stored: 12, days: 31, repriced: 45 };
    const override = { code: "USD", day: "2026-07-01", repriced: 3 };
    const fetch = vi
        .fn()
        .mockResolvedValueOnce(new Response(JSON.stringify(refresh), { status: 200 }))
        .mockResolvedValueOnce(new Response(JSON.stringify(override), { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    const { api } = await import("./api.js");
    await expect(api.refreshRates(30)).resolves.toEqual(refresh);
    await expect(api.setRate("USD", { rubPerUnit: 80, day: "2026-07-01" })).resolves.toEqual(
        override,
    );
});
