# Transaction Rules — functional audit

Baseline: `033063ae` plus working tree. Other work was actively changing import and transaction files during review. References use paths under `server/app` and `web/src` unless qualified. Contract: `docs/rules.md`. No product changes. P1 = data loss, wrong persisted data or misleading financial confirmation; P2 = important correctness/recovery; P3 = usability/maintenance. **Probe** means reproduced with temporary isolated SQLite/TestClient fixtures; **trace** means inspected execution path, not a browser or production reproduction. Product choices are called out separately.

**34 numbered findings**, including adjacent ledger workflows, UX and rollback risks. These are not 34 independent Rules engine failures. Start with #1, #7–9 and #13–15; see release checks at the end.

## Cross-feature findings

1. **P1 · Probe · Deleted accounts can silently retarget rules.** `routers/accounts.py:379–451`, `rules.py:80–93,145`, `routers/rules.py:152–161`. Keep a reserve account, create the last account, save `account equals 3`, delete that empty account and create a different USD account. SQLite returned 3 again; preview on the new account returned `hits:["a"], pending:true`. In databases without ID reuse, the predicate instead becomes dead. PUT also accepted `account=0` (200). Validate every account predicate recursively against owned accounts on save; block deletion with an actionable dependency list or explicitly remap in the same transaction, including paused rules. Test deletion with and without reassignment. Existing reused IDs cannot reliably be repaired from the rule JSON alone.
2. **P1 · Probe + trace · Currency lost before confirmation.** `routers/transactions.py:338–340` stores account denominations as-is. `routers/rules.py:40–46,261–284,363–371` omits currency; `pages/rules/RulesWorkspace.tsx:283` uses `format.ts:money` (always ₽); `model.ts:116–118` labels thresholds ₽. A USD -100.00 preview returned `amount:-10000` with no currency. A numeric threshold also compares USD and RUB identically. Carry account currency through facts, schema, preview and formatter. Decide whether thresholds are nominal per currency or currency-scoped; do not silently introduce FX. Test two accounts with the same nominal amount and distinguish them before Apply.
3. **P1 · Probe · Legacy history and Rules disagree about the winner.** `routers/categories.py:501–578`, `components/CategoryDialogs.tsx:62–79`, `routers/rules.py:284–285,333–345`. A custom rule for “coffee” → A and keyword “coffee” → B: both previews reported zero conflicts. Confirming keyword history assigned B. Rules still predicted A but considered the row protected. The legacy action is explicitly confirmed, not an unattended overwrite. Show custom winners as conflicts, exclude by default, bind confirmation to the relevant rule state. If legacy history intentionally overrides priority, label this exception explicitly.
4. **P2 · Probe · A losing rule can write the comment.** `routers/rules.py:360–373`, `ingest.py:473–477`. A → Food, no comment; B → Travel, comment “from B”; both match. Actual prediction: category A, comment “from B”. The implementation takes the first nonempty comment across *all* hits. Choose and document a policy: preferably use only the winning action, otherwise display separate attribution. Test history, import, sync and preexisting comments.
5. **P2 · Trace · Conversion has no inverse in schema rollback.** `routers/rules.py:218–235`, `server/migrations/versions/0039_transaction_rules.py:downgrade`. Convert clears category keywords; downgrade drops the only remaining rule document. This is a rollback risk, not data loss on ordinary upgrade. Require a pre-conversion backup/export and guard destructive downgrade when documents exist. Reconstructing original keywords from edited rules is not reliable.
6. **P3 · Trace · Invalid but accepted predicates.** `rules.py:79–112,142–149`. Besides account zero, `year=0000` cannot match a valid Python calendar date; non-range `end` fields persist even though ignored. Canonicalize unused fields and validate against the same date domain as transaction entry. Validate the entire document at boundaries, not only in the editor.

## Cost and design

**P2 · Measured CPU risk, not an endpoint SLA.** Local single-process Python loop: 10,000 calls to `Engine.hits` on the same negative “coffee” fact, enabled same-sign rules, each `any` of five description `contains` tests. 10 rules: 0.058 s first term hits, 0.161 s all miss; 200 rules: 1.21 s / 3.29 s. Excludes SQL, JSON and rendering. `routers/rules.py:404–436` executes two full predictions for a nonempty apply under `begin_write`; SQLite uses `BEGIN IMMEDIATE` (`db.py:170`). `pending=true` filters only after building all rows. Full preview lists can carry up to 200 IDs per row. Benchmark actual lock duration and response bytes at 1k/10k/100k rows; separate summary, paged display and streaming confirmation digest. Preserve stale-preview protection and deterministic order. Precompute normalized facts and predicates once per row/batch before adding caches.

**Refactoring seams.** `rules.py:Engine`, `routers/rules.py:predictions/predict`, `ingest.py` and legacy category history should share a decision object (winner, source, applicable comment, protected reason, optional competing hits). Use a fast path when callers need only the winner. Keep explicit manual override distinct from predicted category. `transaction_rules.revision` is stored twice but reads use only JSON (`rules.py:288`, `routers/rules.py:169–176`); choose one authority or assert consistency. Avoid using Python `repr` as the long-term contract for persisted undo state; use a versioned canonical serialization with fixture tests across upgrades.

PostgreSQL adapter note: `pg_runtime.py:190–192,257–262` uses a single application advisory transaction lock, not a per-user lock. Profile unrelated writers during a large apply before changing the locking strategy.

## Contract drift

- `docs/importing.md:4,38–49,172–174` still describes keyword-only categorization and calls the multi-field engine future work. Document custom priority and the explicit exception for keyword-history (`:51–65`). `docs/api.md:171–181` omits Rules endpoints and the category delete/merge 409 dependency. Document limits, revisions, stale confirmation, selection semantics and undo.
- `docs/rules.md:5` describes enabled rule coverage, while `routers/rules.py:284–285` and `pages/rules/Coverage.tsx:108` include legacy keywords. Decide whether to split the counters or document that zero custom rules can still yield 100% coverage. Define overlap versus conflict and distinguish matches from actual writes.

## Verification log

- `.venv/bin/python -m pytest -q server/tests/integration/test_{categories,accounts,imports,manual_sync,rules}.py server/tests/unit/test_ingest_rules_builder_mutation.py` — 200 passed, including 13 Rules integration cases.
- `cd web && ./node_modules/.bin/vitest run src/pages/rules` — 31 passed in two files.
- Additional probes above were temporary and are not regression tests in the tree. Reviewed `web/e2e/rules.spec.ts`; no full browser, production bank sync or PostgreSQL run. Passing suites do not cover the cross-feature counterexamples.

## Import and sync

SQLite handler reproductions; UI paths traced. Explicit alternative category and explicit Uncategorized both survived commit. The bug concerns automatic predictions, not those explicit choices. See #1 for account ID reuse, also reproduced on sync with the old comment.

7. **P1** · **Changing an import account leaves the old category prediction intact.** `web/src/components/ImportPanel.tsx:120–154`, `server/app/routers/imports.py:383–408,430–444`, `server/app/ingest.py:469–477`. Preview an expense routed to A (category 11), then switch to B (whose rule assigns 13). Commit persisted B with category 11. An initially unbound row assigned to B remained uncategorized. Account changes refresh duplicates only; commit cannot distinguish predictions from manual overrides.

8. **P1** · **Ambiguous card suffixes silently route to the first matching account.** `server/app/routers/imports.py:311–319`, `server/app/routers/connections.py:371–379,414–422`. Bind `11222947` and `33442947` to different accounts; import or sync `*2947`. Both chose the first account and its category. Sync did not report the ambiguity. This contradicts `docs/bank-sync.md:67–68`.

9. **P1** · **Sync accepts a routed transaction in the wrong currency.** `server/app/routers/connections.py:448–480`, `server/app/ingest.py:470–494`, `server/app/finance.py:30–47`. Route a RUB −100.00 feed row by card tail to a USD account. Sync persisted `(account currency USD, transaction currency RUB, amount -10000)` and applied the USD account’s rule. Balance computation consumes that amount without currency conversion. Import commit rejects the same mismatch.

10. **P2** · **Archived accounts still receive automatically routed sync rows.** `server/app/routers/connections.py:382–388`, versus `server/app/routers/imports.py:301–304`. Archive an account bound to `4444`. Import preview correctly returned no account, but sync persisted `*4444` on the archived account and applied its category and comment.

11. **P2** · **Goal predictions are invisible in the import category picker.** `web/src/components/ImportPanel.tsx:74–83,361–377`, `web/src/ui/InlineSelect.tsx:116,226–227`, `server/schema.sql:15–18`. A negative transaction matched a goal rule, and the backend persisted the goal category. The import picker excludes goal groups, so the assigned value renders as `—` and cannot be reselected manually.

12. **P2** · **Import comments can change after preview without review.** `server/app/routers/imports.py:95–113,362–373`, `server/app/ingest.py:469–477`. Preview a matching transaction, edit only the rule comment in another tab, then commit the original preview. The new comment was persisted despite never appearing in the preview.

## History and concurrent writers

Isolated SQLite handler reproductions, including controlled interleavings. #3 and #4 were independently reproduced. The transfer and concurrent import cases are adjacent writer defects, not caused by the matcher.

13. **P1** · **Stale apply and undo can affect a replacement category.** `server/app/routers/rules.py:359–375,431,453–459`. Preview a keyword-matched transaction, delete the highest-ID category, recreate a different category with the same keyword. SQLite reused its ID and the original token still applied. Repeat replacement after apply, manually assign the new category, then undo: the new manual assignment was cleared.

14. **P1** · **Undo accepts intervening manual changes.** `server/app/routers/rules.py:449–459`. Apply, manually clear the category, then manually restore it. Undo returned `updated:1` and cleared the manual assignment. The original apply token also worked again after undo. Ledger revisions advanced but never entered the token.

15. **P1** · **Legacy keyword history can categorize an entirely different transaction.** `server/app/routers/categories.py:521,537,557–559,577`. Preview `coffee` for −100; delete the highest-ID transaction and create `coffee machine` for −900000. Despite a new transaction UUID, the old token was accepted and categorized the replacement.

16. **P1** · **Other deletion writers can strand a transfer leg outside Rules history.** `server/app/routers/transactions.py:988–994`, `server/app/transfer_service.py:329–335`, `server/app/routers/admin.py:439–448`. Link a pair between the single-delete detach check and DELETE, or admin-delete one linked leg. Both left the surviving previously categorized transaction with `category_id=NULL`, a dangling transfer ID, zero transfer entities, and no Rules preview row.

17. **P2** · **Preview can mix incompatible snapshots.** `server/app/routers/rules.py:386–389`. Delete a keyword category and insert a matching transaction on another connection after engine loading. Preview predicted the deleted category for a transaction that never coexisted with it. Apply correctly rejected this case with 409.

18. **P2** · **Concurrent imports can duplicate rule-categorized transactions.** `server/app/routers/imports.py:424–456`, `server/app/ingest.py:450–478`. Interleave identical commits after the first reads existing hashes but before its INSERT. Both returned `inserted:1`; both rows persisted.

## Editor and tree

Chromium with fixture API responses; paths relative to `web/src/pages/rules` unless qualified.

19. **P1** · **Unrelated changes discard unsaved drafts.** Edit rule A, collapse the editor, then pause rule B. The editor disappears and the PUT contains A’s original values. Every successful non-reorder save clears the draft. `RulesWorkspace.tsx:211–224,539–545`

20. **P1** · **Invalid date edits silently save the previous date.** Edit an existing date range, enter `31.02.2026`, and click Save. The invalid input is discarded without an alert; Save succeeds using the prior bound. `Tree.tsx:148,165–168`; `web/src/components/TransactionDateFilter.tsx:226–229`

21. **P2** · **No-op reorder forfeits Undo.** Apply a history run, then choose Move to top on the first rule. An unchanged document is PUT, advancing its revision and recording `rules.saved`; the preceding run can no longer be undone. `RulesWorkspace.tsx:225–228,561–564`; `server/app/routers/rules.py:169–176,449–451`

22. **P2** · **Create rule ignores subsequent selections.** Leave a docked draft open, return to Transactions, select a different row and choose Create rule. The old draft remains because navigation state is consumed only during initialization. `RulesWorkspace.tsx:48–65`; `web/src/App.tsx:379–380,400–406`

23. **P2** · **Applying a run strands an open editor.** Open a complete draft, collapse it, apply a history run, then expand the draft. Preview is cleared and Save remains disabled until another edit triggers the preview effect. `RulesWorkspace.tsx:147–172,635,718`

24. **P2** · **Duplicate can create an unsavable draft without explanation.** Duplicate a 96–100-character rule name. Appending ` copy` exceeds the server limit. Preview rejects it, but the error is swallowed and the UI incorrectly says to complete conditions. Other preview errors are likewise hidden. `RulesWorkspace.tsx:154–165,556,635`; `server/app/rules.py:187`

25. **P2** · **Preview misrepresents paused duplicates.** Duplicate a paused rule. Preview sends `enabled: true` and reports matches won; Save sends `enabled: false`. The editor gives no indication that the new rule will remain paused. `RulesWorkspace.tsx:155,553–558,639–642`

26. **P3** · **Reselecting the existing operator destroys input.** Open a populated date-between condition and select “between” again. Both bounds are cleared. Reselecting the same field likewise resets its condition. `Tree.tsx:96–115`

27. **P3** · **Ambiguous accessible names.** Chromium’s accessibility tree exposes both range endpoints as “Date” and both calendar triggers as “Choose date.” Nested group deletion also uses “Remove condition,” without distinguishing the entire group from individual conditions. `Tree.tsx:62–70,148,165`; `web/src/components/TransactionDateFilter.tsx:220–231`

## Coverage, Activity and transaction links

Chromium with fixture APIs. Transfer links are adjacent Transactions defects: Rules normally excludes transfers from uncovered results. For #2, the browser also displayed USD −12.01 and −12.02 identically as −12 ₽. Preserve minor units.

28. **P1** · **Group links can expand the selection to unrelated transaction IDs.** Select one expanded transfer leg and an ordinary transaction, copy the link, reopen it, and select all. Confirmed `[3,1]` became `[3,4,1]`; the count changed from 2 to 3. Delete receives the expanded selection too. `web/src/pages/TransactionsPage.tsx:726-729,1602-1610,2025-2030`; `web/src/engine/transfers.ts:69-105`; `kernel/src/ledger.rs:467-473,525-533`

29. **P1** · **Navigating away during Apply can leave Transactions showing pre-run state.** Delay Apply, click it, and immediately navigate to Transactions. The snapshot loads before the write completes. After success, no second snapshot request occurs; category and comment remain stale. The callback captured `rulesOnly=true`, and same-tab live changes deliberately skip refresh. `web/src/App.tsx:257-263,408-411`; `web/src/pages/rules/RulesWorkspace.tsx:713-719`; `server/app/live.py:82-85`

30. **P2** · **Coverage metrics become contradictory after applying comment-setting rules.** Create a rule with `comment excludes done` and output comment `done`; apply to two identical uncategorized purchases from All rules. Actual backend summary changes from 2 covered to 0, with one suggestion. UI retains **100% coverage / 0 suggestions** while Coverage shows **2 uncovered / 0%**. `web/src/pages/rules/RulesWorkspace.tsx:108-122,720-728`

31. **P2** · **Activity can omit the just-completed run and Undo button.** Delay Apply by 600 ms, click Apply on All rules, then switch to Activity before completion. Confirmed the success banner appeared, but Activity still showed only the earlier save. The handler checks the tab captured before awaiting Apply. `web/src/pages/rules/RulesWorkspace.tsx:173-187,423,729-730`

32. **P2** · **Create rule drops hidden rows.** Enable hidden rows and select a hidden purchase. Create rule navigates to Rules without opening a draft. Selecting hidden and visible purchases creates conditions only for visible ones. Hidden transactions are intentionally outside the snapshot read by the initializer. `web/src/pages/TransactionsPage.tsx:1475-1486`; `web/src/pages/rules/RulesWorkspace.tsx:53-55`; `web/src/store.ts:1550-1553`

33. **P2** · **Single-transfer-leg links never focus their target.** Expand a transfer, select one leg, copy its link, and reopen it. Confirmed zero highlighted rows. The transfer is collapsed, and the focus lookup searches only standalone transaction rows. `web/src/pages/TransactionsPage.tsx:1032-1045,1127-1147`; `web/src/engine/ledgerTable.ts:48-51`; `web/src/components/TransferRow.tsx:51`

34. **P3** · **A successful Apply can look like a failed operation when Activity refresh fails.** Apply from Activity with the follow-up GET returning 503. Confirmed the write succeeded, but the page displayed only the error and stale empty history; the success status is set after the awaited GET. `web/src/pages/rules/RulesWorkspace.tsx:729-730,440`

## Recommended implementation sequence and release checks

1. **Identity and history (#1, #3, #13–17).** Bind confirmations to stable entity UIDs and a monotonic revision, including the post-write revision for undo. Check actual trigger coverage across both databases (`server/schema.sql:827–844,873–894`); do not assume every rule or catalog change bumps ledger revision. Read predictions from one consistent snapshot. Test delete/recreate, clear/restore, repeated confirmation after undo and two-connection interleavings. Require stale requests to reject without writes. Route transfer deletions through one atomic detach/delete operation.
2. **Routing and decisions (#2, #4, #7–12, #18).** Resolve exactly one active compatible account before matching. Surface collisions or currency mismatches instead of picking a destination. Carry manual vs automatic provenance through review, including explicit null; re-preview changed routing or rule actions before commit. Serialize duplicate checks with insertion. Test identical concurrent imports and compare preview, persisted category/comment and subsequent history for every route.
3. **Draft lifecycle (#19–27).** Separate draft editing from document mutations. Close only the draft that was saved. Track invalid raw input and preview errors; distinguish paused simulations. Make no-op saves revision-neutral. Browser checks should assert PUT payloads, not only visible labels.
4. **Read model and selection (#28–34).** Invalidate summary, preview, activity and ledger on committed writes regardless of current tab. Report write success independently from refresh errors. Use delayed and failed requests in tests. Preserve exact selected IDs through transfer grouping and destructive actions; reject unsupported selections explicitly. Repeat browser scenarios against a real test backend before release.
