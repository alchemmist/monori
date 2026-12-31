# iOS verification matrix

Tracking [#233](https://github.com/alchemmist/monori/issues/233). Not release-approved. Status is the strongest observed evidence for the narrow scope named, not parity with Android. No production data or signing identities used.

| Area | Status | Evidence or gap |
| --- | --- | --- |
| Native bridge, API origin restrictions | SIMULATOR VERIFIED | Demo exit, native HTTPS approval and cancellation on a reserved host; no live account here |
| Native HTTPS transport | UNIT TESTED | URL loading protocol tests; real FastAPI loopback integration substitutes HTTP only in a macOS test target |
| Login, registration, logout | INTEGRATION TESTED | Swift `localLedger`, two synthetic accounts and a fresh password login |
| Password recovery, email verification, account deletion | NOT STARTED | No general self-service contract integrated; review before enabling public registration |
| Session refresh | NOT APPLICABLE | Server issues a bearer, no refresh grant; reauthenticate on 401 |
| Session restoration, Keychain, Face ID | UNIT TESTED | Controlled vault tests; verify real enrollment, lockout, reinstall and cancellation |
| App lock, background privacy | IMPLEMENTED | Inactive shield and background reload need lifecycle tests |
| Hosted browser sign-in | UNIT TESTED | Callback validation only; requires HTTPS association, hosted policy and provider checks |
| Real dashboard, real accounts | INTEGRATION TESTED | Swift snapshot and account IDs only; no authenticated UI parity claim |
| Transactions, expense creation, editing, deletion | INTEGRATION TESTED | Swift, FastAPI and SQLite; demo expense also on Simulator |
| Income creation, transfers, categories, budgets | INTEGRATION TESTED | Server tests only, not iOS workflows |
| Financial accuracy, date correctness, idempotency | INTEGRATION TESTED | Exact input tests, leap day, signed minor units, same-key replay; not an exhaustive timezone/currency audit |
| Network recovery | UNIT TESTED | Uncertain outcome guards, no automatic write replay; no live radio failure |
| Demo isolation | SIMULATOR VERIFIED | Edit, menu, exit, fresh server approval; bridge negative tests |
| Push registration, notification preferences | UNIT TESTED | Controlled native tests; separate backend integration. Offline revocation requires the same owner to reconnect |
| Notification routing | IMPLEMENTED | Normal locked entry only; no arbitrary links. Device opens not verified |
| APNs delivery | BLOCKED — EXTERNAL DEPENDENCY | Synthetic sender tests only; requires authorized topic, key, entitlement and device |
| Accessibility | SIMULATOR VERIFIED | Named menu and buttons only; VoiceOver and Dynamic Type audit outstanding |
| Light mode, dark mode, keyboard, safe areas | SIMULATOR VERIFIED | Reviewed synthetic dashboard, entry, keyboard, menu, ledger and approval; English only |
| Compact iPhone, large iPhone, XCUITest | SIMULATOR VERIFIED | iPhone 17e and 18 Pro Max, iOS 27.3. Two cases per device, screenshots in result bundles |
| Swift tests, backend tests | INTEGRATION TESTED | `make ios-test`, `make ios-integration`, focused pytest and disposable DB coverage |
| Rust tests, frontend tests | UNIT TESTED | `make cargo-test`, Vitest, Quick and bridge tests |
| Android regression | UNIT TESTED | `make android-check`; no APK or emulator review |
| Web regression | UNIT TESTED | Production build, unit and component suites; not a deployed browser test |
| Simulator build | SIMULATOR VERIFIED | Debug archive installed on dedicated simulators |
| Physical device build, release configuration, privacy manifests | IMPLEMENTED | Unsigned arm64 archive validated locally, example build number 42. Not a signed installation |
| Physical device testing | BLOCKED — EXTERNAL DEPENDENCY | READY FOR DEVICE VERIFICATION — EXTERNAL BLOCKER |
| TestFlight preparation | IMPLEMENTED | [Runbook](RELEASE.md), no signing, upload or distribution |
| CI, documentation | IMPLEMENTED | [Simulator instructions](Simulator.md), `make wiki-check`, manual native workflow; PR size exceeds the normal Quality Graph gate |

## Release blockers

Run the full signed lifecycle and authenticated financial UI matrix, including network transitions, OIDC, opt-out, accessibility and performance. Validate privacy disclosures, account management and supported destinations with the owner. Web-only data migration, MCP, admin controls and file export are not enabled in the iOS settings adapter. Review push registration callbacks on the shipping Tao version and APNs delivery on a physical device. No independent release-workflow review result was obtained.
