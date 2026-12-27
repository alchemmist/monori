# Copyright (c) 2026
"""Compile QG and bind its resolver transport to the repository's admission job."""

import argparse
import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path

import yaml

TRAIN = Path(".github/workflows/quality-graph-train.yml")


class WorkflowDumper(yaml.SafeDumper):
    """Indent sequence items consistently with the generated workflow."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        """Use block indentation even for lists nested under a mapping key."""
        super().increase_indent(flow, indentless=False)


def bind(source):
    start = source.index("  qg-admit:\n")
    end = source.index("  qg-verified:\n", start)
    job = yaml.safe_load(source[start:end])["qg-admit"]
    resolve, upload = job["steps"]
    script = resolve["run"]
    guard = "jq -e '.protected == true and .commit.sha == env.GITHUB_SHA' <<< \"$branch\" >/dev/null"
    if script.count(guard) != 1:
        raise ValueError("Expected one protected head guard in admission")
    script = script.replace(
        guard,
        """
jq -e '.protected == true and (.commit.sha | test("^[0-9a-f]{40}$"))' <<< "$branch" >/dev/null
if ! jq -e '.commit.sha == env.GITHUB_SHA' <<< "$branch" >/dev/null; then
  echo 'reason=superseded' >> "$GITHUB_OUTPUT"
  echo 'Main advanced before admission. No lease acquired.' >> "$GITHUB_STEP_SUMMARY"
  exit 0
fi
""".strip(),
    )
    first = script.index("status=$(curl ")
    last = script.index('test "$status" = 200\n', first) + len('test "$status" = 200\n')
    resolve["run"] = (
        script[:first]
        + (
            'gh api "repos/$GITHUB_REPOSITORY/contents/scripts/release/train.py?ref=$GITHUB_SHA" '
            "-H 'Accept: application/vnd.github.raw+json' > train.py\n"
            "python3 -I train.py resolve > state.json\n"
        )
        + script[last:]
    )
    del resolve["env"]["RESOLVER"], resolve["env"]["LEASE_TOKEN"]
    resolve["env"]["RELEASE_WATCH"] = "${{ vars.RELEASE_WATCH }}"
    job["environment"] = {"name": "qg-admission", "deployment": False}
    job["permissions"] = {"actions": "read", "contents": "read", "deployments": "read"}
    job["concurrency"] = {"group": "monori-train-admission", "cancel-in-progress": False}
    upload["if"] = "steps.resolve.outputs.reason != 'superseded'"
    job["steps"].append(
        {
            "name": "Reserve this candidate until verification and GitOps handoff finish",
            "if": "steps.resolve.outputs.reason == 'admitted'",
            "uses": "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a",
            "with": {
                "name": "monori-train-lease-v1",
                "path": upload["with"]["path"],
                "if-no-files-found": "error",
            },
        }
    )
    # No checkout or project code in the job with cancellation permission.
    # The release handoff requires every job to succeed on admitted runs.
    outcome = {
        "name": "Admission: ${{ needs.qg-admit.outputs.reason }}",
        "needs": ["qg-admit"],
        "runs-on": "ubuntu-latest",
        "permissions": {"actions": "write"},
        "timeout-minutes": 2,
        "steps": [
            {
                "if": "needs.qg-admit.outputs.reason == 'admitted'",
                "run": 'echo "Candidate admitted; verification is pending." >> "$GITHUB_STEP_SUMMARY"',
            },
            {
                "if": "needs.qg-admit.outputs.reason != 'admitted'",
                "env": {"GH_TOKEN": "${{ github.token }}"},
                "run": (
                    'echo "No candidate. Quality checks did not run." >> "$GITHUB_STEP_SUMMARY"\n'
                    'gh api --method POST "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/cancel"\n'
                    "sleep 60\n"
                    'echo "::error::Cancellation was not acknowledged; no checks ran."\n'
                    "exit 1\n"
                ),
            },
        ],
    }
    text = yaml.dump(
        {"qg-admit": job, "qg-admission-result": outcome},
        Dumper=WorkflowDumper,
        sort_keys=False,
        width=110,
    )
    return (source[:start] + textwrap.indent(text, "  ") + source[end:]).replace(
        "run qg generate.", "run scripts/release/render.py --write."
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        for path in ("qg.yaml", ".prettierignore"):
            shutil.copyfile(path, root / path)
        for command in ("generate", "validate"):
            subprocess.run(["qg", command, "--root", work], check=True)
        train = root / TRAIN
        train.write_text(bind(train.read_text()))
        for path in root.rglob("*"):
            if not path.is_file() or path.name == "qg.yaml":
                continue
            target = path.relative_to(root)
            if args.write:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
            elif not target.exists() or path.read_bytes() != target.read_bytes():
                raise SystemExit(
                    f"Stale {target}; run scripts/release/render.py --write with QG installed"
                )
    if Path(".github/workflows/quality-graph-push.yml").exists():
        raise SystemExit("The old push workflow would duplicate the train")


if __name__ == "__main__":
    main()
