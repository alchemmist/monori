# Socrat main runner

Both PR and release train Quality Graph jobs run on GitHub-hosted Ubuntu runners.
They share GitHub concurrency limits. Visual regression uses ARM; frontend budgets
use Ubuntu 24.04. Other checks and the image build use `ubuntu-latest`.

The separate `github-release.yml` workflow still uses `monori-main` for image
publication, promotion and GitHub release creation. During a Socrat outage, set
`SOCRAT_PAUSED=true` before starting a new release workflow to use GitHub-hosted
runners for those jobs. This does not move queued jobs or stop the ARC listener.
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
