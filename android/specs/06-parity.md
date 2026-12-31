# 06 — Functional scope and acceptance journeys

Use docs, implementation and web/e2e/*.household.ts as executable references. Build a parity checklist with status (verified, implemented but unverified, blocked, not started), test evidence and genuine server limitations. Aim for full user-facing parity; priorities indicate order, not permission to stop. Never reimplement unsupported web-only operations by guessing server behavior.

## P0 — Daily use

1. New or existing user connects to their instance. Empty account state is useful. Existing data appears without manual import. Show correct identity, server, sync status, retry and logout.
2. Accounts: list active/archived, balance, currency, detail filtered ledger. Add/edit account, type, color/icon, opening amount and date, archive/restore and supported ordering/deletion. Respect restrictions for referenced accounts. Verify opening changes propagate to budget and overview.
3. Ledger: browse complete history, search, account/category/date/amount filters and reset. Verify canonical ordering for same-day rows. Add, inspect, edit, categorize and delete manual transactions. Support the actual distinction between payments, purchases, income and transfers. Historical edits update all affected screens.
4. Transfers: choose different source/destination, date, amounts and supported conversion details. Use actual transfer operation, not two independent writes. Inspect both sides, edit/delete per contract. Verify internal transfers do not inflate spending.
5. Budget: navigate months across years; assign/edit/clear cells (zero clears); show available, overspending and positive carry. Category/group CRUD, kinds, ordering, archive/restore where supported. Verify January expense with February linked refund against docs/budgeting.md: January spending changes, credit posts in February, no duplicate available income.
6. Overview: real kernel-backed KPIs, period and account filters, expenses and income breakdown, meaningful empty states. Where current Monori requires one currency, surface that restriction and a path to valid selection. Do not fabricate exchange rates.

## P1 — Complete financial workflows

- Split transaction editing with exact sum validation and cancellation. Linked refunds including split parts and unlinking. Multi-select and supported bulk operations, hiding/restoring, archived category visibility and uncategorized cleanup. Protect against partial bulk failure. Inspect private transaction link semantics before implementing authenticated navigation.
- Goals, annual budget view, distribution, recurring payments and history wherever supported. Compare actual web journeys and kernel contexts. Analytics with yearly detail and drill-down. Mobile presentation must not overwrite desktop dashboard geometry.
- Rules: list, add/edit/delete, priority and preview on representative transactions, clear distinction between preview and apply. Match server classification; no divergent client matcher.
- Statement import via Storage Access Framework: supported formats only, metadata and account selection, preview, categorization, duplicate indications, explicit commit and outcome. Verify cancellation before commit makes no changes. Respect upload limits, clean temporary files and avoid broad storage permissions. Export/workbook via user-chosen destination, preserving contract precision limits.
- Connections and bank sync: inspect available connectors and capability flags. Show date scope, account scope, progress, errors and completion. For T-Bank pass the selected local account ID and required dates; missing accountId can broaden scope. Confirm any multi-account operation. Use fixtures only for testing; never connect real banks or persist bank secrets.

## P2 — Remaining parity

Audit settings, account management, currency tools, workbook journeys, advanced ledger filters, history, dashboard customization and any remaining web functionality. Distinguish desktop-only layout controls, browser-local SQL/OPFS features, administrative actions and actual API gaps. Do not embed browser engines, add arbitrary SQL endpoints or silently claim parity. Document justified mobile equivalents and unresolved gaps. Do not spend time on widgets, marketing, AI, telemetry or monetization before core acceptance.
