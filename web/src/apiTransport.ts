import { sessionToken, demoRoute } from "./demo/session.js";
import { forgetLedger } from "./ledgerCache.js";
import { traceRead } from "./loadTrace.js";
import { sendWrite } from "./live.js";
import type { Id } from "./types.js";
import { z } from "zod";

export function readToken() {
    try {
        return sessionToken();
    } catch {
        return null;
    }
}

const tokenHeader = (token: string | null): Record<string, string> => {
    return token == null || token === "" ? {} : { Authorization: `Bearer ${token}` };
};

export const apiFetch = (url: string, opts: RequestInit = {}, session = readToken()) => {
    const headers = tokenHeader(session);
    if (opts.headers instanceof Headers) {
        for (const [name, value] of opts.headers.entries()) headers[name] = value;
    } else if (Array.isArray(opts.headers)) {
        for (const [name, value] of opts.headers) headers[name] = value;
    } else if (opts.headers != null) {
        Object.assign(headers, opts.headers);
    }
    if (opts.method != null && opts.method !== "GET") return sendWrite(url, opts, headers);
    traceRead(url, headers);
    return fetch(url, { ...opts, headers });
};

export class ApiConflict extends Error {}

export const json =
    <Schema extends z.ZodType>(schema: Schema, session = readToken()) =>
    async (response: Response): Promise<z.output<Schema>> => {
        if (!response.ok) {
            expireSession(response, session);
            let detail = `${response.status} ${response.statusText}`;
            try {
                const body: unknown = await response.json();
                const missing = z
                    .object({
                        detail: z.object({
                            reason: z.literal("missing_baseline"),
                            accountIds: z.array(z.number().int()),
                        }),
                    })
                    .safeParse(body);
                if (missing.success)
                    detail = `No verified baseline for ${missing.data.detail.accountIds.map((id) => `#${id}`).join(", ")}. Choose a period ending today first. Only complete or confirmed empty results count.`;
                if (
                    typeof body === "object" &&
                    body !== null &&
                    "detail" in body &&
                    typeof body.detail === "string"
                ) {
                    detail = body.detail;
                }
            } catch {
                detail = `${response.status} ${response.statusText}`;
            }
            if (response.status === 409) throw new ApiConflict(detail);
            throw new Error(detail, { cause: response.status });
        }
        return schema.parse(await response.json());
    };

export interface OkResponse {
    ok?: boolean;
    set?: number;
}

export interface IdResponse {
    id: Id;
}

function expireSession(response: Response, session: string | null) {
    if (
        response.status === 401 &&
        !response.url.includes("/api/auth/") &&
        session != null &&
        session !== "" &&
        session === readToken()
    ) {
        if (demoRoute()) {
            window.location.reload();
            return;
        }
        forgetLedger();
        localStorage.removeItem("monori_token");
        window.location.replace("/login");
    }
}
