#!/usr/bin/env bash
set -euo pipefail

repository=$PWD
workspace=$(mktemp -d)
trap 'rm -rf "$workspace"' EXIT

# mutmut hands --max-children straight to a process pool that rejects a zero worker count,
# so a stray empty or zero value here would abort the whole sweep at startup. Stop with a
# clear message rather than let an unusable number reach the pool.
argv=("$@")
for ((i = 1; i < ${#argv[@]}; i++)); do
  if [ "${argv[i]}" = "--max-children" ]; then
    workers=${argv[i + 1]:-}
    if ! [[ "$workers" =~ ^[1-9][0-9]*$ ]]; then
      echo "mutmut.sh: --max-children must be a positive integer, got '${workers:-<empty>}'" >&2
      exit 2
    fi
  fi
done

mkdir -p "$workspace/monori/ci" "$workspace/monori/server" "$workspace/server" "$workspace/ci" "$workspace/tools"
cp -R common "$workspace/monori/common"
cp -R ci/lib "$workspace/monori/ci/lib"
cp -R ci/quality_graph "$workspace/monori/ci/quality_graph"
cp ci/__init__.py "$workspace/monori/ci/__init__.py"
cp -R server/app "$workspace/monori/server/app"
cp -R server/schema "$workspace/monori/server/schema"
cp -R server/migrations "$workspace/monori/server/migrations"
cp server/__init__.py server/schema.sql "$workspace/monori/server/"
cp -R server/tests "$workspace/server/tests"
cp -R ci/compute "$workspace/ci/compute"
cp -R ci/tests "$workspace/ci/tests"
ln -s ../../server/tests "$workspace/monori/server/tests"
ln -s ../../ci/tests "$workspace/monori/ci/tests"
cp -R performance "$workspace/performance"
cp -R deploy "$workspace/deploy"
cp -R tools/frontend-perf "$workspace/tools/frontend-perf"
cp -R .github "$workspace/.github"
cp -R .quality-graph "$workspace/.quality-graph"
cp -R scripts "$workspace/scripts"
cp qg.yaml "$workspace/qg.yaml"
cp Makefile "$workspace/Makefile"
cp AGENTS.md pyproject.toml uv.lock "$workspace/"
mkdir -p "$workspace/docs"
cp -R docs/README.md docs/wiki "$workspace/docs/"

if [ -d mutants ]; then
  cp -R mutants "$workspace/mutants"
fi

set +e
(cd "$workspace" && env -u GITHUB_STEP_SUMMARY -u MUTATION_SUMMARY_PATH MONORI_REPOSITORY_ROOT="$repository" \
  "$repository/.venv/bin/python" -P "$repository/scripts/mutmut_launcher.py" "$repository/.venv/bin/mutmut" "$@")
status=$?
set -e

if [ -d "$workspace/mutants" ]; then
  replacement="$repository/mutants.replacement"
  rm -rf "$replacement"
  mv "$workspace/mutants" "$replacement"
  rm -rf "$repository/mutants"
  mv "$replacement" "$repository/mutants"
fi

exit "$status"
