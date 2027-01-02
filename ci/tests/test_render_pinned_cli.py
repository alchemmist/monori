# Copyright (c) 2026
import importlib.util
import textwrap
from pathlib import Path
from types import ModuleType

import yaml

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = textwrap.dedent(
    """
    jobs:
      qg-admit:
        if: "github.ref_protected"
        steps:
          - name: Resolve
            run: |
              jq -e '.protected == true and .commit.sha == env.GITHUB_SHA' <<< "$branch" >/dev/null
              status=$(curl -fsS "$API")
              test "$status" = 200
              case "$reason" in
                admitted)
                  export BASE_SHA="$base" ;;
                *) exit 1 ;;
              esac
            env:
              RESOLVER: stub
              LEASE_TOKEN: stub
          - name: Upload
            if: "always()"
            with:
              path: lease.json
      qg-verified:
        steps: []
    """
).strip("\n")


def load_render() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "render_pinned_cli", ROOT / "scripts/release/render.py"
    )
    if spec is None or spec.loader is None:
        msg = "Cannot load the release renderer"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pinned_cli_step_starts_on_its_own_line() -> None:
    rendered = load_render().bind(FIXTURE)
    jobs = yaml.safe_load(rendered)["jobs"]
    prepare = next(
        step
        for step in jobs["qg-admit"]["steps"]
        if step.get("name") == "Prepare pinned GitHub CLI without checking out candidate code"
    )
    run = prepare["run"]
    assert run.startswith("set -euo pipefail\n")
    assert '"""set' not in run
    assert 'cd "$RUNNER_TEMP"\ncurl ' in run
    assert run.rstrip().endswith('>> "$GITHUB_PATH"')
