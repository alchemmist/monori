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
    pool = "${{ vars.SOCRAT_PAUSED != 'true' && 'monori-main' || 'ubuntu-latest' }}"
    job["runs-on"] = pool
    job["steps"].insert(
        0,
        {
            "name": "Prepare pinned GitHub CLI without checking out candidate code",
            "if": "runner.environment == 'self-hosted'",
            "shell": "bash",
            "run": """
set -euo pipefail
cd "$RUNNER_TEMP"
curl -fsSL --retry 1 --max-time 45 --proto '=https' --proto-redir '=https' \\
  https://github.com/cli/cli/releases/download/v2.108.0/gh_2.108.0_linux_amd64.tar.gz -o cli.tar.gz
echo '09e70fd99387e52be0194131aafbac111d3404970ccc0a936f77654bba5f691e  cli.tar.gz' | sha256sum -c -
mkdir -p cli
tar -xzf cli.tar.gz --strip-components=2 -C cli gh_2.108.0_linux_amd64/bin/gh
echo "$RUNNER_TEMP/cli" >> "$GITHUB_PATH"
""".lstrip(),
        },
    )
    resolve["env"].update(MAIN_SHA="${{ inputs.main_sha }}", OPERATION="${{ inputs.operation }}")
    script = (
        """
if [[ -n ${MAIN_SHA:-} && ( $MAIN_SHA != "$GITHUB_SHA" || $OPERATION != release ) ]]; then
  echo '::error::Clock requires operation=release and main_sha equal to the dispatched commit.'
  exit 1
fi
""".lstrip()
        + resolve["run"]
    )
    guard = (
        "jq -e '.protected == true and .commit.sha == env.GITHUB_SHA' <<< \"$branch\" >/dev/null"
    )
    if script.count(guard) != 1:
        raise ValueError("Expected one protected head guard in admission")
    script = script.replace(
        guard,
        """
jq -e '.protected == true and (.commit.sha | test("^[0-9a-f]{40}$"))' <<< "$branch" >/dev/null
tip=$(jq -er .commit.sha <<< "$branch")
if [[ $tip != "$GITHUB_SHA" ]]; then
  gh api "repos/$GITHUB_REPOSITORY/compare/$GITHUB_SHA...$tip" |
    jq -e '.status == "ahead" and .merge_base_commit.sha == env.GITHUB_SHA' >/dev/null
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
    job.setdefault("outputs", {})["deployed"] = "${{ steps.resolve.outputs.deployed }}"
    resolve["run"] += """
deployed=$(jq -er '.deployed | select(test("^[0-9a-f]{40}$") and length == 40)' state.json)
echo "deployed=$deployed" >> "$GITHUB_OUTPUT"
"""
    del resolve["env"]["RESOLVER"], resolve["env"]["LEASE_TOKEN"]
    job["if"] += (
        " && github.ref == 'refs/heads/main' && (inputs.operation == 'release' || (github.event_name == 'workflow_dispatch' && inputs.operation == 'dev') || (github.event_name == 'repository_dispatch' && "
        "github.event.action == 'monori-release' && github.actor == 'alchemmist'))"
    )
    job["environment"] = {"name": "qg-admission", "deployment": False}
    job["permissions"] = {"actions": "read", "contents": "read", "deployments": "read"}
    job["concurrency"] = {"group": "monori-train-admission", "cancel-in-progress": False}
    job["steps"].append(
        {
            "name": "Reserve this candidate until verification and GitOps handoff finish",
            "if": "steps.resolve.outputs.reason == 'admitted'",
            "uses": "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
            "with": {
                "name": "monori-train-lease-v1",
                "path": upload["with"]["path"],
                "if-no-files-found": "error",
            },
        }
    )
    outcome = {
        "name": "Admission: ${{ needs.qg-admit.outputs.reason }}",
        "needs": ["qg-admit"],
        "runs-on": "ubuntu-latest",
        "permissions": {},
        "timeout-minutes": 5,
        "steps": [
            {
                "if": "needs.qg-admit.outputs.reason == 'admitted'",
                "name": "Report admission",
                "run": """
set -euo pipefail
echo "Release admitted" >> "$GITHUB_STEP_SUMMARY"
for tool in curl jq ssh-keygen; do command -v "$tool" >/dev/null; done
if [[ '${{ vars.MONORI_STAGED == 'enabled' }}' != true ]]; then
  echo '::warning::Commissioning not confirmed at repository scope. Check production-auto MONORI_STAGED before migration.'
fi
if [[ '${{ vars.MONORI_COMPATIBLE_PAIR == format('{0}:{1}', needs.qg-admit.outputs.deployed, github.sha) }}' != true ]]; then
  echo '::warning::Compatibility approval not visible at admission. Operator review may still be pending.'
fi
if ! curl --silent --fail --max-time 8 --max-filesize 128 --proto '=https' https://dev.monori.alchemmist.xyz/revision.txt | grep -Ex '[0-9a-f]{40}' >/dev/null; then
  echo '::warning::Public Dev revision unavailable. Check release-access before deployment.'
fi
""".strip(),
            },
            {
                "if": "needs.qg-admit.outputs.reason != 'admitted'",
                "run": 'echo "::error::No candidate. Quality checks did not run."\nexit 1\n',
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
        generated = bind(train.read_text())
        templates = Path(__file__).parent
        target = train.with_name("github-release.yml")
        target.write_text(
            generated.splitlines()[0]
            + "\n"
            + (templates / "entry.yaml").read_text()
            + "jobs:\n"
            + generated.split("\njobs:\n", 1)[1]
            + textwrap.indent((templates / "stages.yaml").read_text(), "  ")
        )
        raw = target.read_text().replace(
            "github.event_name == 'schedule'", "github.event_name == 'repository_dispatch'"
        )
        workflow = yaml.safe_load(raw)
        jobs = workflow["jobs"]
        jobs["workflow-graph"]["needs"].extend(["commissioning", "qg-admission-result"])
        for name in ("accept", "image", "qg-verified"):
            jobs[name]["if"] = "success() && " + jobs[name]["if"]
        for name in ("visual-regression", "frontend-budgets"):
            jobs[name]["continue-on-error"] = True
            jobs["qg-verified"]["needs"].remove(name)
        formatted = yaml.dump(workflow, Dumper=WorkflowDumper, sort_keys=False, width=1000)
        target.write_text(raw.splitlines()[0] + "\n" + formatted)
        train.unlink()
        ignore = root / ".prettierignore"
        ignore.write_text(ignore.read_text().replace(TRAIN.name, target.name))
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
