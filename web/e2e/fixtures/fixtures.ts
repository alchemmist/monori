import { test as base, expect } from "@playwright/test";
import type { APIRequestContext, Page } from "@playwright/test";
import { authTokenSchema, parseJson, snapshotSchema, userSchema } from "../../src/apiSchemas.js";
import type { Snapshot } from "../../src/types.js";

export interface TestUser {
    email: string;
    password: string;
    token: string;
    api: Api;
}

// Every date-sensitive surface (current-month highlight, YTD, forecasts) reads
// the browser clock, so the suite pins it to one instant and seeds all data
// around it — tests stay deterministic across month/year rollover.
const FIXED_NOW = new Date("2026-06-15T12:00:00");
export const YEAR = 2026;
export const MONTH = 6; // June, 1-based

export function disposableCredentials(tag: string) {
    const namespace = process.env["E2E_NAMESPACE"] ?? "local";
    if (!/^[a-z0-9-]{1,28}$/.test(namespace)) throw new Error("Invalid E2E namespace");
    const nonce = crypto.randomUUID().replaceAll("-", "").slice(0, 16);
    return {
        email: `e2e-${namespace}-${tag}-${nonce}@example.com`,
        password: crypto.randomUUID(),
    };
}

// Only postcondition reads are available to browser tests.
class Api {
    private readonly headers: { authorization: string };

    constructor(
        private readonly request: APIRequestContext,
        token: string,
    ) {
        this.headers = { authorization: `Bearer ${token}` };
    }

    async snapshot(): Promise<Snapshot> {
        const res = await this.request.get("/api/snapshot", { headers: this.headers });
        expect(res.ok(), `GET /api/snapshot -> ${res.status()}`).toBeTruthy();
        return parseJson(res, snapshotSchema);
    }
}

export async function makeUser(request: APIRequestContext, tag = "u"): Promise<TestUser> {
    const { email, password } = disposableCredentials(tag);
    const reg = await request.post("/api/auth/register", { data: { email, password } });
    expect(reg.ok(), `register -> ${reg.status()}`).toBeTruthy();
    await parseJson(reg, userSchema);
    return signIn(request, email, password);
}

export async function signIn(
    request: APIRequestContext,
    email: string,
    password: string,
): Promise<TestUser> {
    const tok = await request.post("/api/auth/token", {
        maxRedirects: 0,
        form: { username: email, password },
    });
    expect(tok.ok(), `token -> ${tok.status()}`).toBeTruthy();
    const { access_token: token } = await parseJson(tok, authTokenSchema);
    return { email, password, token, api: new Api(request, token) };
}

export const test = base.extend<{ user: TestUser }>({
    // Each test owns its world: a fresh user registered through the real
    // signup API, with a read-only client bound to its token. Isolation is
    // per-tenant, so tests parallelize against the one shared stack.
    // playwright's fixture callback is conventionally named `use`, but oxlint
    // reads that as a React hook — `provide` keeps the linter out of it
    user: async ({ request }, provide, testInfo) => {
        await provide(await makeUser(request, `w${testInfo.workerIndex}`));
    },
});

export { expect };

const SECTION_PATHS = {
    Budget: "/budget",
    Dashboard: "/dashboard",
    Transactions: "/transactions",
    Accounts: "/accounts",
    Categories: "/categories",
    Rules: "/rules",
    Settings: "/settings",
    Admin: "/admin",
} as const;

export async function expectPath(page: Page, pathname: string) {
    await expect(page).toHaveURL(
        (url) => url.pathname === pathname && url.search === "" && url.hash === "",
    );
}

// Programmatic login: pin the clock, drop the real token into localStorage and
// land in the authed app. Specs other than auth.spec use this so their setup
// does not re-test the login form.
export async function openApp(page: Page, user: Pick<TestUser, "token">) {
    await page.clock.install({ time: FIXED_NOW });
    await page.addInitScript((token) => localStorage.setItem("monori_token", token), user.token);
    await page.goto("/");
    await expectPath(page, "/budget");
    await expect(page.locator(".sidebar")).toBeVisible();
}

export async function gotoSection(page: Page, label: keyof typeof SECTION_PATHS) {
    await page.locator(".sidebar__item", { hasText: label }).first().click();
    await expectPath(page, SECTION_PATHS[label]);
}

export async function reloadCurrentPage(page: Page) {
    const { pathname, search, hash } = new URL(page.url());
    await page.reload();
    await expect(page).toHaveURL(
        (url) => url.pathname === pathname && url.search === search && url.hash === hash,
    );
}

// Swap the signed-in tenant on an already-open page (the clock stays pinned —
// clock.install survives reloads). Registered as another init script because
// openApp's one re-runs on every reload and would put the old token back;
// init scripts run in registration order, so the later tenant wins.
export async function switchUser(page: Page, user: TestUser) {
    await page.addInitScript((token) => {
        // a token swap is a tenant switch: wipe the previous tenant's persisted
        // UI state (docked tabs etc.) so it cannot leak ids across users
        localStorage.clear();
        localStorage.setItem("monori_token", token);
    }, user.token);
    await reloadCurrentPage(page);
    await expect(page.locator(".sidebar")).toBeVisible();
}
