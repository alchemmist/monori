# 01 — Platform and boundaries

Target a real installable app on phones and tablets, not a responsive web shell. Default to minSdk 26 unless a dependency or project policy justifies another floor. Choose a stable supported compile/target SDK and compatible AGP, Kotlin, Compose BOM, Gradle and JDK. Record exact versions and why. Use Gradle Kotlin DSL, wrapper from a trusted distribution with checksum and version catalog. Keep local.properties, generated artifacts, signing keys and SDK paths untracked. Document a clean checkout build from the repository root. No global toolchain replacements or automatic license acceptance.

## Architecture

- Single activity, Material 3 Compose, lifecycle-aware Flow collection, typed navigation arguments (IDs, not financial objects), screen state in ViewModels with immutable UI models and explicit events. Use AndroidX navigation, structured coroutines, one clear dependency composition root. Start simple; packages by feature and shared responsibility, not dozens of empty Gradle modules.
- Separate network DTOs, session-scoped repository, kernel adapter, local persistence and display models. One authoritative revision of financial state per session. Screens observe it; no per-tab copies that drift after edits. Keep transport and Rust details out of composables. Inject clocks, dispatchers and transport where tests need control.
- Prefer OkHttp with Kotlin serialization or an equivalent maintained typed stack. Explicitly handle form, JSON, files and error envelopes. Use DataStore for non-sensitive preferences only. Choose Room if indexed local queries warrant it; avoid redundant persistence of the same ledger.
- Dispatch networking, disk, JSON conversion and Rust calls off main. Cancel stale work on navigation where safe. Distinguish cancellation from failure. Persist safe navigation and filter state across recreation. Do not persist credentials or sensitive drafts in SavedState by default.
- Every feature ships vertically: real data, real actions, pending state, validation, recovery, accessibility, tests. Previews and fixtures are development-only, never a fallback for failed requests. No dead controls, placeholder destinations or fake trend lines.

## First checkpoint

Record repository revision, prerequisites available/missing, selected package ID (check existing namespace first), SDK matrix, emulator/device plan, and a short parity inventory. Keep moving: a running build plus tested small feature beats an architecture manifesto. Follow root size rules; structure reviewable slices but do not open PRs or rearrange other agents' branches. Avoid staging unrelated changes, including evolving spec files.
