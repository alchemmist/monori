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

# mutmut keeps one global sandbox in /tmp and every run enters it, so two concurrent sweeps
# on one machine corrupt each other. Refuse rather than produce numbers that look real.
# pgrep exits 1 when nothing matches (idle, expected) and >=2 on its own error; only those
# two outcomes plus a successful match are accepted, so a broken SSH connection aborts here
# rather than being mistaken for an idle host and shipping over an in-progress sweep.
if ! probe=$(ssh "$host" 'pgrep -f "[b]in/mutmut"' </dev/null 2>/dev/null); then
  case $? in
  1) ;; # pgrep found no running sweep: the host is idle.
  *)
    echo "cannot check for a running sweep on $host (ssh or pgrep failed) - aborting before it could be overwritten" >&2
    exit 1
    ;;
  esac
elif [ -n "$probe" ]; then
  echo "a mutmut sweep is already running on $host - wait for it, or use a different host" >&2
  exit 1
fi

echo "-- shipping $repository to $host:~/$directory"
# Git history travels because the diff gate reads it; the venv does not, since it is built
# for the host platform from uv.lock. mutants/ travels too: it holds the verdict cache, and
# without it the host would re-measure every mutant from scratch.
tar -cf - \
  --exclude=.venv --exclude=web/node_modules --exclude=target \
  --exclude=web/dist --exclude=__pycache__ --exclude=.mypy_cache \
  --exclude=.ruff_cache --exclude=web/reports --exclude=web/test-results \
  --exclude=web/.stryker-tmp --exclude=mutants/data . |
  # The remote paths are single-quoted so $directory is resolved by the remote shell
  # against $HOME, which keeps a name with a space or a dollar sign in one directory.
  ssh "$host" 'mkdir -p "$HOME/'"$directory"'" && tar -xf - -C "$HOME/'"$directory"'"'

echo "-- building the Linux environment on $host"
ssh "$host" 'cd "$HOME/'"$directory"'" && uv sync --locked --group mutation'

echo "-- starting the sweep on $host"
# The remote Makefile already scales workers to the host's core count; only override it when
# the caller names a count, so an unset MUTMUT_JOBS never reaches mutmut as --max-children 0.
jobs_assignment=''
if [ -n "$jobs" ]; then jobs_assignment="MUTATION_JOBS=$jobs "; fi
ssh -n "$host" "cd \"\$HOME/$directory\" && setsid nohup env ${jobs_assignment}make m-back >mutback.log 2>&1 </dev/null & echo started"
echo "  progress: ssh $host 'tail -f ~/$directory/mutback.log'"
