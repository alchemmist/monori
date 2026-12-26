# Transaction rules

Rules evaluate the original transaction in priority order. A category match is a prediction, not permission to overwrite a manual assignment. Saving, pausing and reordering rules must not rewrite history. A history run requires a preview and explicit confirmation.

Coverage counts transactions for which an enabled rule would assign a category. The uncovered selection is computed on demand and opened in Transactions via a private selection link. Existing links represent fixed sets of transaction IDs, not saved queries.

## Compatibility and controls

- Open **Rules** in an authenticated ledger. A rule has a nested match-all/match-any tree, a category and an optional comment. The target category must be compatible with the transaction sign. Amount conditions use the magnitude in integer kopecks, with a separate direction condition. Date and amount ranges include both endpoints.
- Custom rules take precedence over category keywords. **Convert keywords to rules** moves all active income/expense keyword sets into ordered groups in one write and clears the converted keyword fields. A stale conversion or an oversized tree leaves all keywords intact. There is no automatic conversion on upgrade.
- Import previews and bank sync use account-specific facts after routing. A manual category choice in the import preview takes precedence at commit. A proposed comment fills an empty comment only.
- **Run rules** previews visible, unsplit, non-transfer transactions without linked refunds. Filter by date or uncheck rows to narrow the run. Only unassigned rows can change. If the preview no longer matches the ledger, refresh it before retrying. **Activity** can undo the most recent run only while its post-run ledger and rules are unchanged.
- Rule sets are limited to 200 rules and 1,000 terms, with at most five levels of groups and 32 children per group. Coverage uses the existing private ledger-link limit of 10,000 rows. This page is not available in the offline demo.
