# Monori iOS native session

This Swift 6 package is not yet linked into Tauri. Run `make ios-test` on macOS 14+ with Swift Testing. The library targets iOS 15+. Tests intercept URLSession with URLProtocol or inject a synthetic transport. They require neither signing nor a live account.

## Integration contract

- Create `MobileSession(server:)` only after native approval of the server. An address without a scheme defaults to HTTPS. A path prefix is allowed; the trailing `api` segment is added once. Never expose arbitrary server selection to a remote frame.
- Call `login(email:password:)` from the dedicated sign-in flow. The returned UUID is a session handle, not a credential for the server. No disk persistence. Cancel the enclosing Swift task on caller cancellation.
- Decode `APIRequest` from the mobile fetch envelope (`method`, `/api/` path with optional query, lowercase headers and optional base64 body). Only `authorization: Bearer <handle>` selects the native bearer. Token issuance cannot use the generic request route. Paths with encoded segments are deliberately unsupported pending endpoint inventory.
- Encode `APIResponse` as status, permitted headers and base64 body. Preserve HTTP conflicts and 304; a transport error does not establish whether a write committed. Never retry a write automatically. The 64 MiB decoded response bound is provisional; measure large ledgers before enabling the adapter.
- Logout before switching servers or accounts. Logout and authenticated 401 close the instance. Discard its UI state and create a fresh instance for the next sign-in. Demo must never receive this service.

No JS binding, registration, SSO, Keychain, biometric unlock or release channel is enabled by this package. See [verification](PROGRESS.md).
