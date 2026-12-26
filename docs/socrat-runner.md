# Socrat main runner

The `portable` profile in `qg.yaml` selects `monori-main` only for scheduled or manually dispatched verification on protected `main`.
PR checks stay hosted. Release uses the same three-slot pool for publish, promotion and GitHub release.
The pool is shared, not a priority queue. The ARC image includes Rust, PostgreSQL and Chromium dependencies.
Six checks stay hosted: `docs-links` (Lychee downloads and external links),
`image` (Buildx), `test-slow`, `frontend-performance` and
`frontend-budgets` (Compose), and
`visual-regression` (ARM + Docker). These jobs can still queue. Do not mount a host socket.

For an outage, set the repository variable `SOCRAT_PAUSED=true` before starting a new run.
This selects GitHub-hosted runners; it does not move jobs already queued or stop the ARC listener.
Remove the variable to resume. Follow the Homelab ARC runbook for isolation and smoke tests.

`scripts/setup-socrat.sh` extracts checksum-pinned Ubuntu Noble amd64 packages and GitHub CLI
in runner temporary storage without sudo. Refresh package digests against signed Ubuntu indexes
and the CLI digest against its upstream release. Retest OCI archive copying before changing the image.

Restrict `socrat-main` to the `main` branch only. Populate the release secrets from their original
source using the GitHub environment settings or `gh secret set NAME --env socrat-main` interactively:
`HARBOR_USERNAME`, `HARBOR_PASSWORD`, `HOMELAB_DEPLOY_KEY`, `RELEASE_LITELLM_API_KEY`.
Do not store credentials in Git. Environment secrets override matching repository names. Verify
all consumers and a successful release after migration before removing repository copies. Until then,
repository copies remain available outside the environment. The automatic `GITHUB_TOKEN` needs no migration.
