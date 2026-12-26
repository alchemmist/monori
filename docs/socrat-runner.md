# Socrat runner pilot

Keep PRs and production on GitHub-hosted runners during the pilot. Only the manual smoke job
requests `monori-main`. Follow the Homelab ARC runbook for registration and isolation checks.

Restrict `socrat-main` to the `main` branch only. Populate the release secrets from their original
source using the GitHub environment settings or `gh secret set NAME --env socrat-main` interactively:
`HARBOR_USERNAME`, `HARBOR_PASSWORD`, `HOMELAB_DEPLOY_KEY`, `RELEASE_LITELLM_API_KEY`.
Do not store credentials in Git. Environment secrets override matching repository names. Verify
all consumers and a successful release after migration before removing repository copies. Until then,
repository copies remain available outside the environment. The automatic `GITHUB_TOKEN` needs no migration.
