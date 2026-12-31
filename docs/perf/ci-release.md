# CI and release timing study

Snapshot: 31 December 2026. Code base `2bc6edd1`. No rollout, remote benchmark,
production credentials or shared database used. [Job table](ci-jobs.csv) covers
474 successful executions in the supplied export and 1,088 grouped step rows.
Time-to-start uses run creation, not eligibility. Runner-minutes sum observed
intervals, not bills. Blank path fields are not on the reference chain.
Cache temperature and transport bytes cannot be inferred from job metadata.
Step medians are independent; do not subtract them from job medians.

## Reproduction

```sh
uv run --locked --group ci python scripts/ci_timings.py 52943005364 > /tmp/attempts.jsonl
uv run --locked --group ci python scripts/ci_path.py 52943005364 'dev / accept' < /tmp/attempts.jsonl
MONORI_TEST_CHROMIUM=1 uv run --locked --group test pytest -q server/tests server/fixtures/tests scripts/tests -m 'not integration' --durations=20
make mfk-web mfk-compare
make MFK_PYTHON="$(uv python find --managed-python 3.15)" mfk-parity-check
```

Pass more run IDs to the exporter as separate arguments. Use a full clone.
Trace follows the latest finishing observed prerequisite of each job at its
workflow SHA, including local reusable calls and literal matrix job names.
It estimates wait, not runner queue time. It does not evaluate expressions,
model environment approvals, or recover absent jobs from earlier attempts.
Use only complete attempts with unambiguous job names. The first failure time
is job completion, not the first failing assertion. No raw logs are exported.

Sample: 20 Release run IDs and [Android verification](https://github.com/alchemmist/monori/actions/runs/52955965584).
Attempts after the first for 52850830775 and 52877220228 were incomplete due
to API 502s. Do not combine manual maintenance, admission-only runs, cancelled
runs or unfinished attempts with successful releases. Failure to final update
was 318 and 226 seconds on 52951947713 and 52955440525, respectively. These
include clock reaction and cleanup; they do not measure TERM latency.

## Reference critical path

[52943005364](https://github.com/alchemmist/monori/actions/runs/52943005364)
reached Dev acceptance in 3,330 s, then failed downstream. Peak 16 runners,
7,867 allocated seconds including failure. Admission and graph took 30 s from
creation; flaky was created a second later, waited 238 s to start and ran for
1,869 s. It finished 1,364 s after frontend performance. Even removing this
entire tail leaves 32:46 to acceptance with other intervals held fixed.
Seventeen npm install steps occupied 464 runner-seconds, not 464 wall seconds.

Dev repeatedly reported stale public revision, then HTTP 400 and incomplete
backend replicas. No evidence that Argo polling alone caused this. The observer
now rejects unhealthy samples before resource enumeration, preserving every
success predicate. Admission warnings cannot substitute for protected checks.
No Prestable, signing, published APK or update metadata timing was established.

## Local measurements and boundaries

| Workload | Before | After | Interpretation |
| --- | ---: | ---: | --- |
| Ten fresh serial pytest invocations | 17.56 s | 12.01 s | One validator case; deferred ASGI initialization, no shared pytest cache |
| Unit selection with Chromium | 305.79 s | 250.11 s | One pair, 2,890 passed, one skipped, 480 deselected each; no coverage instrumentation |
| Three static TBank DOM calls within those runs | 92.00 s | 11.42 s | Only polling interval changes; no change to limits, assertions or production timing |
| Cold QG dependency installation and runtime import | 86.54 s | 6.42 s | macOS ARM, separate empty uv caches, CPython 3.15 vs 3.14; not a full collection |

Validator: `server/tests/unit/test_account_validators.py::test_validate_color_accepts_six_digit_hex`,
`UV_NO_SYNC=1`, ten `uv run --locked --group test pytest -q` processes, adding
`-p no:cacheprovider -p monori.ci.lib.single_case` after the change. All 3,304
server collection IDs matched. A mixed pytest/Vitest smoke took 8.01 s for
20 fresh attempts. A successful Vitest process with no match was rejected.
Cost order is a lane heuristic, not learned durations. Browser execution stays
serial. No cross-run verdict cache or distributed shard protocol was introduced.
The 1,690-attempt target and coverage equivalence remain unverified.

[Collector log](https://github.com/alchemmist/monori/actions/runs/52943005364/job/163913859682):
`lupa==2.8` built 09:56:06–09:59:06 under 3.15. QG `be876482` locks a Linux
3.14 wheel. Compare `UV_PYTHON=3.14` and `3.15` with distinct `UV_CACHE_DIR`
and `UV_PROJECT_ENVIRONMENT` using `uv run --project "$QG" --locked --package quality-graph-github python -c 'import lupa, qg_github.runtime'`.
Only subsequent steps receive the override at packaging. Earlier failure can
still incur compilation. Verified CPython 3.15 wheel, archive checksums, replay
and 44 Chromium scenarios. Local WASM build took 19.16 s, warm compare 1.39 s.
Android x86 Linux tool archive: 17,060,830 bytes, 52.50 s local download;
checksum and mocked ABI routing tested, not Linux runtime, SDK, KVM or signing.

No measured basis for reducing Lighthouse runs, combining advisory gates,
sharing database state, changing credential scopes or adding browser shards.
Local npm ci took 4.32 s with existing caches; not a hosted install comparison.
Docker buildx was unavailable. OCI timing instrumentation does not establish
transfer savings. Registry, fixtures, cold hosted setup, frontend perf and
rollout need controlled follow-up. Do not infer the Dev target from local gains.

## Rollback

Revert the affected commits in reverse order. Revert Android before the shared
installer; retain a CLI matching the locked WASM schema. Remove the packaging
`GITHUB_ENV` override to restore collector interpreter selection. Regenerate
Release from source after any admission change. No infrastructure rollback,
lease clearing, database action or approval change is required.
