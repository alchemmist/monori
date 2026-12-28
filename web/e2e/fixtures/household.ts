import { readFile, readdir, rename, unlink, lstat } from "node:fs/promises";
import { join } from "node:path";
import { z } from "zod";
import artifact from "../../src/demo/household.json" with { type: "json" };
import { signIn, test as base, type TestUser } from "./fixtures.js";

const record = z.strictObject({
    case: z.string().nullable(),
    origin: z.string(),
    email: z.string().regex(/^browser-[a-f0-9]{24}@example\.invalid$/),
    password: z.string().min(32),
    fingerprint: z.string(),
    ids: z.record(z.string(), z.number().positive().int()),
});
const handles = z.strictObject({
    "purchase.pending": z.number().positive().int(),
    "groceries.2026-06-15": z.number().positive().int(),
});

export type Visibility = "visible" | "debit-hidden" | "credit-hidden" | "both-hidden";
export async function claim(baseURL: string | undefined, visibility: Scenario | Visibility | null) {
    const root = process.env["E2E_HOUSEHOLDS"];
    const pool = root != null && visibility != null ? join(root, visibility) : root;
    if (pool == null || pool === "" || baseURL == null || baseURL === "")
        throw new Error(
            "Run scripts/pgtests/run.sh --browser or supply a fresh private E2E_HOUSEHOLDS pool",
        );
    const dir = await lstat(pool);
    if (!dir.isDirectory() || (dir.mode & 0o077) !== 0 || dir.uid !== process.getuid?.())
        throw new Error("Expected a private browser pool");
    for (const name of (await readdir(pool)).sort()) {
        if (!/^\d{4}\.json$/.test(name)) continue;
        const path = join(pool, name);
        const claimed = join(pool, crypto.randomUUID());
        try {
            await rename(path, claimed);
        } catch (error) {
            if (error instanceof Error && "code" in error && error.code === "ENOENT") continue;
            throw error;
        }
        try {
            const file = await lstat(claimed);
            if (!file.isFile() || (file.mode & 0o077) !== 0)
                throw new Error("Expected private credentials");
            const input = record.safeParse(JSON.parse(await readFile(claimed, "utf8")));
            if (
                !input.success ||
                input.data.origin !== baseURL ||
                input.data.case !== visibility ||
                input.data.fingerprint !== artifact.fingerprint
            )
                throw new Error("Wrong browser origin or household revision");
            return input.data;
        } finally {
            await unlink(claimed);
        }
    }
    throw new Error("No unused household left; provision a larger fresh pool with E2E_COPIES");
}

export const test = base.extend<{
    visibility: Visibility | null;
    household: Pick<TestUser, "token"> & {
        snapshot: TestUser["api"]["snapshot"];
        ids: z.infer<typeof handles>;
    };
}>({
    visibility: [null, { option: true }],
    household: async ({ baseURL, request, visibility }, provide) => {
        const copy = await claim(baseURL, visibility);
        const user = await signIn(request, copy.email, copy.password);
        await provide({
            token: user.token,
            snapshot: () => user.api.snapshot(),
            ids: handles.parse(copy.ids),
        });
    },
});

export type Scenario =
    | "sync"
    | "visual"
    | "goal"
    | "chart"
    | "statement"
    | "rule-history"
    | "rule-selection"
    | "keywords"
    | "split"
    | "refund"
    | "workbook"
    | "destination"
    | "template"
    | "activity"
    | "opening"
    | "unused"
    | "filters"
    | "bounds";
export function scenario(name: Scenario) {
    return base.extend<{
        prepared: Pick<TestUser, "token"> & { snapshot: TestUser["api"]["snapshot"] };
    }>({
        prepared: async ({ baseURL, request }, provide) => {
            const copy = await claim(baseURL, name);
            const user = await signIn(request, copy.email, copy.password);
            await provide({ token: user.token, snapshot: () => user.api.snapshot() });
        },
    });
}

export function offline(name: "sync" | "visual") {
    return base.extend({
        user: async ({ baseURL, request }, provide) => {
            const record = await claim(baseURL, name);
            await provide(await signIn(request, record.email, record.password));
        },
    });
}
