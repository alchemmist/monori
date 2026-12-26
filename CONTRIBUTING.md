# Contributing

## Development environment

The dev toolchain is set up for **Ubuntu** (24.04 or newer — it ships Python
3.12, which the server requires). On Windows, work inside **WSL** with an Ubuntu
distribution; on other Linux distros you will have to adapt the package names
and repositories yourself.

Open a terminal (WSL on Windows) and run this one command to prepare the whole
environment — base tools, Node 22, `uv`, and the linters that `make check`
needs but that are not in the Ubuntu repositories:

```sh
sudo apt-get update && \
sudo apt-get upgrade -y && \
sudo apt-get install -y \
  make git curl ca-certificates build-essential jq \
  python3 python3-venv python3-pip \
  podman \
  shellcheck vim zip unzip htop zsh && \
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo bash - && \
sudo apt-get install -y nodejs && \
sudo npm install -g npm@latest && \
sudo npm install -g @anthropic-ai/claude-code @openai/codex && \
curl -LsSf https://astral.sh/uv/install.sh | sh && \
export PATH="$HOME/.local/bin:$PATH" && \
uv tool install semgrep && \
uv tool install podman-compose && \
sudo curl -fsSL -o /usr/local/bin/hadolint \
  https://github.com/hadolint/hadolint/releases/latest/download/hadolint-Linux-x86_64 && \
sudo chmod +x /usr/local/bin/hadolint && \
bash <(curl -fsSL https://raw.githubusercontent.com/rhysd/actionlint/main/scripts/download-actionlint.bash) && \
sudo mv actionlint /usr/local/bin/ && \
```

Notes:

- The rest of the linters and formatters (`ruff`, `mypy`, `bandit`, `sqlfluff`,
  `yamllint`, `codespell`, `pip-audit`, `prettier`, `stylelint`, `markdownlint`,
  `htmlhint`) are pulled in automatically by `uv` and `npm` when you run the
  `make` targets, so you don't install them by hand.
- `gitleaks` and `shfmt` are not in apt either; grab their release binaries from
  GitHub if you want `make audit-secrets` and `make lint-shell` to pass locally.
- Just running the app (`make up`, or `make api` + `make web`) needs only `uv`,
  Node, `make`, and `podman` + `podman-compose`. The extra linters matter only
  for the full `make check`.

## Troubleshooting

**apt says `Temporary failure resolving 'archive.ubuntu.com'` / packages have
"no installation candidate".** This is broken DNS inside WSL, not a missing
package — apt can't download the repository indexes, so every package looks
absent. Fix the resolver, then re-run the setup command:

```sh
printf '[network]\ngenerateResolvConf = false\n' | sudo tee /etc/wsl.conf
sudo rm -f /etc/resolv.conf
sudo tee /etc/resolv.conf >/dev/null <<'EOF'
nameserver 8.8.8.8
nameserver 1.1.1.1
EOF
sudo chattr +i /etc/resolv.conf   # stop WSL from regenerating it
```

Then run `wsl --shutdown` from Windows PowerShell, reopen WSL, and confirm with
`getent hosts archive.ubuntu.com` (it should print an IP).

## GitHub releases

After `Release` succeeds on `main`, `Publish GitHub release` tags the promoted SHA
(starting at `v0.0.1`). Rerun the publication job to retry without deploying again.
A tagged or superseded SHA is skipped. No local command is required.

Automatic releases increment the patch version. To override it, run
`make release-minor` or `make release-major` while `Release` is running on
`main`. These commands and `make release-patch` use `gh workflow run` to
start publication for the current remote `main` SHA. The manual run waits for
CI to succeed, then publishes before the queued automatic patch. Once a SHA
is released, another dispatch will not change its version.

For English highlights, set the Actions secret `RELEASE_LITELLM_API_KEY`
and variable `RELEASE_LITELLM_BASE_URL` (HTTPS API root including `/v1`).
Use a dedicated key and a trusted endpoint:
the latest 40 first-parent commit messages and associated PR and closing issue
titles and descriptions may be sent there. Each PR (or commit without a PR)
uses `muse-glimmer-1.5-30b` first, then `v-deepseek-uc`. Each model gets up to
three attempts with 1s and 2s backoff for transient errors or invalid output.
Requests have a 30s timeout and share a 10-minute budget per release.
If neither model produces valid notes, that section falls back to the PR title or
commit subject. The collapsed
commit list links to the full history if the release body would be too large.

Run `python3 -m unittest discover -s scripts/release` to test publication offline.
