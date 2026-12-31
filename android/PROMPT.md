# Monori Android — autonomous implementation brief

Build and deliver a complete native Android client for this repository's self-hosted Monori server. Implement it now, not just a design or roadmap. Kotlin + Jetpack Compose for the app, the existing Rust `mfk` kernel for financial semantics. No WebView wrapper, server fork, mock-only deliverable or parallel Kotlin budgeting engine.

## Start immediately — specs are arriving while you work

Read root AGENTS.md, docs/README.md and relevant contracts. Start with environment discovery, existing API and kernel mapping, Android project bootstrap and a running Compose shell. Do not wait for further specs. **Before each milestone, after long builds, before committing and before finishing, re-list android/specs/*.md and reread new or changed files.** They are part of this assignment. Reconcile earlier work where needed. Until `android/specs/READY.md` exists the brief is still expanding; keep doing unblocked implementation. Never busy-wait. Track milestones, specs read, actual commands, blockers and next steps in android/PROGRESS.md so another session can resume.

Work in android/ by default. Other agents may be editing financial code and tests. Do not reset, stash, stage or rewrite their work. Keep this brief and specs intact. Keep Android build prerequisites out of existing non-Android workflows. No push, deploy, release signing, real bank access or production data. Follow repository rules including English project content. Avoid changing shared contracts; document blockers and continue independent work.

## Delivery sequence

1. Inspect local Java, SDK, NDK, Rust targets, Gradle and emulator availability. Bootstrap reproducible project with wrapper, stable compatible pinned versions, manifest, theme, navigation and testable app state. Build debug APK early. If blocked by tooling, continue writing production code and runnable tests, document exact missing prerequisites. Do not claim unrun checks.
2. Prove a real vertical slice: choose server → authenticate → load real user data → calculate via Rust → show accounts and ledger → create an expense → refresh and verify on server. Prioritize this over broad scaffolding.
3. Expand to full everyday budgeting and transaction workflows, dashboard, accounts, transfers, categories, rules, recurring items, imports, sync and settings. Audit web journeys against server capabilities. Adapt to phones rather than copying desktop layouts.
4. Harden privacy, session lifecycle, offline behavior, accessibility, large datasets, failure recovery and multi-device changes. Add realistic automated tests, installation docs and reproducible verification. Iterate until acceptance checks pass or specific external blockers remain.

Do not stop after planning, scaffolding or the first slice. Work autonomously through the backlog, documenting decisions and verified gaps. Never simulate success. Finish with build artifact location, working features, actual test results, limitations and precise next actions.
