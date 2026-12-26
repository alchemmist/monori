# Frontend budgets

The manual `frontend-shadow.yml` workflow dispatches Socrat Compute only on protected
`main` at an enrolled revision. It never falls back to a hosted measurement.

The remote job is deliberately disabled until a trusted image pair is enrolled for an exact
revision. The `socrat-frontend` environment must allow only the `main` branch, no tags, and hold
its own `SOCRAT_COMPUTE_TOKEN` scoped to `frontend-shadow` only. Do not reuse the probe grant.
Set the repository variable `SOCRAT_FRONTEND_SHA` to that full enrolled SHA before the run.
No checkout or arbitrary inputs reach the credential-bearing job. If the selected remote path
fails, it does not silently substitute hosted data. Unset the variable to disable manual execution.
The remote native report is separate from local calibration records. Do not enable
remote routing on the bounded Compute pilot or the shared release runner.
