#!/usr/bin/env bash
# Copyright (c) 2026
# Run the Python mutation sweep on a machine with more cores than a laptop.
#
#   MUTMUT_HOST=socrat-0 bash scripts/mutmut-remote.sh
#
# Start a sweep once and leave it alone: both halves mutate the tree they run in, mutmut in a
# shared /tmp sandbox and Stryker in place, so a second copy launched to check on the first does
# not sit beside it, it corrupts it. Mutants interleave, verdicts stop meaning anything, and the
# tree is left holding mutated source. Watch progress with the tail command printed at the end.
#
# A sweep re-measures roughly 1200 mutants an hour on 8 workers, so the wall clock is set
# by cores rather than by the laptop. The repository and the mutants/ cache travel together:
# the cache is what keeps the run incremental, and shipping it costs far less than letting a
# fresh machine rediscover thousands of verdicts. The host needs only uv - the venv is built
# there from uv.lock.
set -euo pipefail

host=${MUTMUT_HOST:?set MUTMUT_HOST=user@host}
directory=${MUTMUT_DIR:-mutmutation}
jobs=${MUTMUT_JOBS:-}
repository=$(git rev-parse --show-toplevel 2>/dev/null || pwd)

# Quote a value for the remote shell as a single-quoted literal: each embedded quote is
# closed, one literal quote inserted, and the run reopened, so a directory such as cache$USER
# reaches the host verbatim instead of being expanded or word-split by the remote shell.
q() {
  local out="" rest=$1
  while [ -n "$rest" ]; do
    if [ "${rest:0:1}" = "'" ]; then
      out="${out}'\''"
    else
      out="${out}${rest:0:1}"
    fi
    rest=${rest:1}
  done
  printf "'%s'" "$out"
}

# mutmut keeps one global sandbox in /tmp and every run enters it, so two concurrent sweeps
# on one machine corrupt each other. Refuse rather than produce numbers that look real.
# pgrep exits 1 when nothing matches (idle, expected) and >=2 on its own error; only those
# two outcomes plus a successful match are accepted, so a broken SSH connection aborts here
# rather than being mistaken for an idle host and shipping over an in-progress sweep.
# The status is captured in the branch itself: inside `if !` the $? is the negated status
# (always 0), so `case $?` would read success and abort every idle host.
if probe=$(ssh "$host" 'pgrep -f "[b]in/mutmut"' </dev/null 2>/dev/null); then
  : # the probe connected; a non-empty result below means a sweep is live.
elif [ $? -eq 1 ]; then
  probe='' # pgrep found no running sweep: the host is idle.
else
  echo "cannot check for a running sweep on $host (ssh or pgrep failed) - aborting before it could be overwritten" >&2
  exit 1
fi
if [ -n "$probe" ]; then
  echo "a mutmut sweep is already running on $host - wait for it, or use a different host" >&2
  exit 1
fi

echo "-- shipping $repository to $host:~/$directory"
# Git history travels because the diff gate reads it; the venv does not, since it is built
# for the host platform from uv.lock. mutants/ travels too: it holds the verdict cache, and
# without it the host would re-measure every mutant from scratch.
# The directory is single-quoted for the remote shell (q) and placed beside the remote $HOME
# as adjacent words, so $HOME still expands there while a name holding a dollar sign, a space
# or a quote stays one literal directory instead of being expanded or word-split.
upload=$(mktemp)
tar -cf "$upload" \
  --exclude=.venv --exclude=web/node_modules --exclude=target \
  --exclude=web/dist --exclude=__pycache__ --exclude=.mypy_cache \
  --exclude=.ruff_cache --exclude=web/reports --exclude=web/test-results \
  --exclude=web/.stryker-tmp --exclude=mutants/data .
# shellcheck disable=SC2029
ssh "$host" "mkdir -p \"\$HOME/\"$(q "$directory") && tar -xf - -C \"\$HOME/\"$(q "$directory")" <"$upload"
rm -f "$upload"

echo "-- building the Linux environment on $host"
# shellcheck disable=SC2029
ssh "$host" "cd \"\$HOME/\"$(q "$directory") && uv sync --locked --group mutation"

echo "-- starting the sweep on $host"
# The remote Makefile already scales workers to the host's core count; only override it when
# the caller names a count, so an unset MUTMUT_JOBS never reaches mutmut as --max-children 0.
jobs_assignment=''
if [ -n "$jobs" ]; then jobs_assignment="MUTATION_JOBS=$jobs "; fi
# shellcheck disable=SC2029
ssh -n "$host" "cd \"\$HOME/\"$(q "$directory") && setsid nohup env ${jobs_assignment}make m-back >mutback.log 2>&1 </dev/null & echo started"
echo "  progress: ssh $host 'tail -f ~/$directory/mutback.log'"
