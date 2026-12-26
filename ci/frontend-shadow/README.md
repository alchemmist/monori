# Frontend budget shadow

The standalone graph measures the pushed `main` SHA, never a base revision. It is not a PR
requirement or release dependency. It neither replaces the existing hosted comparison nor uses
its cache. Regenerate with `uv run --group quality-graph bash ci/frontend-shadow/render.sh --write`
and verify with the same command without `--write`. The small post-generation step adds the
path filters, exact SHA routing, protected environment and immutable uploader pins.

The default hosted job builds the application and nginx once via the existing isolated Compose
stack, seeds only its temporary database and runs 8 Lighthouse routes plus 3 SPA transitions.
Retrieve `frontend-samples-<attempt>` and `quality-result-frontend-hosted-<attempt>` from the
workflow run. A red measurement is visible but is not a merge gate. Do not combine hosted results
with isolated Linux results to calibrate a blocking profile. Use `tools/frontend-perf/calibrate.mjs`
only for independent runs of the same workload on the same controlled environment.

The remote job is deliberately disabled until a trusted image pair is enrolled for an exact
revision. The `socrat-frontend` environment must allow only the `main` branch, no tags, and hold
its own `SOCRAT_COMPUTE_TOKEN` scoped to `frontend-shadow` only. Do not reuse the probe grant.
Set the repository variable `SOCRAT_FRONTEND_SHA` to that full enrolled SHA before the run.
No checkout or arbitrary inputs reach the credential-bearing job. If the selected remote path
fails, it does not silently substitute hosted data. Unset the variable to use hosted execution
again. The remote native report is separate from local calibration records. Do not enable
remote routing on the bounded Compute pilot or the shared release runner.

On GitHub-hosted Ubuntu the runner uses `/opt/google/chrome/chrome` for Playwright and
Puppeteer, including the SPA transitions. The system installation can use Ubuntu's sandbox
profile. Both launchers must open a page before the Compose build starts. A missing or broken
installation stops the job; the check does not weaken AppArmor or disable Chrome's sandbox.
The browser version in recorded samples is part of the calibration identity.
