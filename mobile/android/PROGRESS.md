# Android release engineering

The active Tauri project was absent from the audited main tree. The Android release baseline brings in only the mobile client and its build inputs, not the legacy Compose project or developer SDK. The web demo now authenticates remotely, so the isolated mobile demo initializes the shared household snapshot and MFK locally instead. It never uses the server demo endpoint.

Local validation on macOS ARM64: debug build, lint (warnings, no errors), Rust Android Clippy, bridge tests, release build and isolated signing. A disposable API 36 emulator accepted an in-place test update from 0.0.10 to 0.0.11, retained a synthetic address, rejected a different signer and a downgrade, and exercised the bundled dashboard, accounts, transaction form and Back. Test versions are not released tags. The ARM64 signed build measured 15,690,301 bytes; hashes and fingerprints vary with temporary keys. No production identity or publication was exercised.

Pending: hosted Linux and x86_64 validation, owner provisioning, first authorized public downloads and independent production-key verification. See the [runbook](RELEASE.md). No update UI or installer is part of this release integration.

A fresh emulator also exposed late Chromium messages racing Activity teardown during resource overlay changes. The main-frame listener now ignores destroyed owners and the session synchronizes worker submission with shutdown. The smoke harness waits for AOSP overlays and fails on an app crash rather than retrying installation.
