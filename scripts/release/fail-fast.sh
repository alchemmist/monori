#!/usr/bin/env bash
# Embedded at generation time. This job never checks out or executes candidate code.
set -euo pipefail
run="repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID"
while :; do
  if ! jobs=$(gh api --paginate --slurp "$run/jobs?per_page=100" | jq -ce '[.[].jobs[]]'); then
    echo '::warning::Job status unavailable; retrying without assuming failure'
    sleep 15
    continue
  fi
  failed=$(jq -r '[.[] | select(.conclusion == "failure" or .conclusion == "timed_out" or .conclusion == "startup_failure" or .conclusion == "action_required" or .conclusion == "stale")] | .[].id' <<<"$jobs")
  if [[ -n $failed ]]; then
    echo "Stopping Release $GITHUB_RUN_ID after failed jobs: $failed" | tee -a "$GITHUB_STEP_SUMMARY"
    gh api -X POST "$run/cancel" --silent || {
      sleep 10
      continue
    }
    sleep 45
    gh api -X POST "$run/force-cancel" --silent
    exit 1
  fi
  if jq -e 'any(.[]; .name == "qg-verified" and .status == "completed")' <<<"$jobs" >/dev/null; then
    jq -e 'any(.[]; .name == "qg-verified" and .conclusion == "success")' <<<"$jobs" >/dev/null
    exit 0
  fi
  sleep 15
done
