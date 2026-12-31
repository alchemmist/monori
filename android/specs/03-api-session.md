# 03 — Self-hosted API, authentication and privacy

Verify docs/api.md, configuration.md, server routers and actual web requests. Maintain a small endpoint matrix in Android docs: feature, path/method, encoding, response, error cases and tests. Do not invent refresh-token, mobile SSO, idempotency, pagination or conflict endpoints.

## Connect

- Fresh install starts with server address, a concise self-hosting explanation and an explicit Connect action. Normalize trailing slashes, preserve supported reverse-proxy prefixes, append /api exactly once. Reject ambiguous URLs, embedded credentials, query and fragment. Show the effective destination before sign-in. Test trailing slash, subpath and malformed input.
- HTTPS with platform validation. No trust-all certificates, credential forwarding on redirects or automatic server discovery. Permit local HTTP only via narrowly scoped development configuration for isolated tests. Document emulator host access. Never silently fall back to a hosted instance.
- Detect actual sign-in policy. Password grant uses form `username` (email) and `password` at POST /api/auth/token; verify identity with GET /api/auth/me. Support registration where enabled. Handle field errors, 403 policy, 409 conflicts, unavailable server and invalid certificate distinctly. No MCP tokens as substitutes for app login.
- Inspect current OIDC flow before implementing. Use a system browser and only a supported, validated native return flow. Never scrape browser cookies, embed an IdP, pass bearer tokens through arbitrary intents or invent a mobile callback. If unsupported, document the precise missing contract and show honest SSO-only guidance. Continue other work.
- Store bearer credentials encrypted using Android Keystore-backed keys, not plain preferences. Never retain passwords. Handle expiry, invalidated keys and concurrent 401s with one transition. A 403 is not automatically an expired session. Logout cancels requests and polls, invalidates the session generation, clears sensitive caches, drafts, native sessions, history and back stack. A late previous-user response must be discarded even if both users have identical numeric IDs.
- Scope persistence by canonical server AND verified user. Exclude sensitive storage from backup/device transfer. No payload logging, analytics SDKs, secrets in fixtures, financial data in crash messages or URLs in telemetry. No unnecessary permissions. Use system file pickers. Require confirmation before destructive actions.

## Errors

Map schema 422, semantic 400/404/409, auth, rate limit, timeouts, malformed JSON, unsupported protocol and unknown failures separately. Parse field paths where possible; render safe actionable messages, not raw server pages. Read unknown additive JSON fields tolerantly, never default a missing financial field to zero. Test camelCase and actual snake_case exceptions (import rows, rules preview). Respect empty vs null vs omitted on PATCH-like updates.
