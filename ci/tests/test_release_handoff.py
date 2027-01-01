# Copyright (c) 2026
import json
from pathlib import Path

import yaml

from monori.ci.lib.flaky_tests import SubprocessExecutor

ROOT = Path(".github/workflows")
SOCRAT_ROUTE = "vars.SOCRAT_PAUSED != 'true' && 'monori-main' || 'ubuntu-latest'"


def test_android_confirmation_requires_verified_version(tmp_path: Path) -> None:
    jobs = yaml.safe_load((ROOT / "release-downstream.yml").read_text())["jobs"]
    confirm = jobs["android-confirm"]
    assert confirm["needs"] == ["github-release", "android-build", "android-publish"]
    assert "!cancelled()" in confirm["if"]
    assert "needs.github-release.outputs.version != ''" in confirm["if"]
    assert confirm["permissions"] == {}
    assert "needs.android-publish.outputs.published" in str(confirm["steps"])
    script = confirm["steps"][0]["run"]
    for build, publish, version, ok in [
        ("success", "success", "0.0.12", True),
        ("skipped", "success", "0.0.12", False),
        ("success", "skipped", "", False),
        ("success", "failure", "0.0.12", False),
        ("success", "success", "", False),
        ("success", "success", "0.0.11", False),
    ]:
        result = SubprocessExecutor().run(
            (
                "env",
                "-i",
                f"BUILD={build}",
                f"PUBLISH={publish}",
                "EXPECTED=0.0.12",
                f"PUBLISHED={version}",
                "bash",
                "-c",
                script,
            ),
            str(tmp_path),
            10,
        )
        assert (result.returncode == 0) is ok


def test_chromium_tests_contribute_to_both_coverage_gates() -> None:
    for workflow in ("quality-graph.yml", "github-release.yml"):
        jobs = yaml.safe_load((ROOT / workflow).read_text())["jobs"]
        steps = jobs["python-pytest-unit"]["steps"]
        commands = [step.get("run", "") for step in steps]
        [install] = [cmd for cmd in commands if "playwright install" in cmd]
        [tests] = [cmd for cmd in commands if "make pytest-unit" in cmd]
        assert commands.index(install) < commands.index(tests)
        assert "MONORI_TEST_CHROMIUM=1" in tests
        assert "COVERAGE_FILE=coverage-parts/unit.cov" in tests


def test_non_admitted_dispatch_fails_without_cancel_permission() -> None:
    jobs = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    outcome = jobs["qg-admission-result"]
    assert outcome["needs"] == ["qg-admit"]
    assert outcome["permissions"] == {}
    admitted, idle = outcome["steps"]
    assert admitted["if"] == "needs.qg-admit.outputs.reason == 'admitted'"
    assert "env" not in admitted
    assert "secrets." not in admitted["run"]
    assert "vars.MONORI_STAGED" in admitted["run"]
    assert "vars.MONORI_COMPATIBLE_PAIR" in admitted["run"]
    assert "https://dev.monori.alchemmist.xyz/revision.txt" in admitted["run"]
    assert "cancel" not in admitted["run"]
    assert "github.event" not in admitted["run"]
    assert idle["if"] == "needs.qg-admit.outputs.reason != 'admitted'"
    assert "env" not in idle
    assert "/cancel" not in str(jobs)
    assert idle["run"].endswith("exit 1\n")
    assert all("uses" not in step for step in outcome["steps"])


def test_release_explicitly_binds_stage_secrets() -> None:
    release = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    probe = yaml.safe_load((ROOT / "release-access.yml").read_text())["jobs"]["check"]
    assert release["dev"]["secrets"] == probe["secrets"]
    for name in ("dev", "downstream"):
        workflow = yaml.safe_load((ROOT / f"release-{name}.yml").read_text())
        names = workflow["on"]["workflow_call"]["secrets"]
        assert release[name]["secrets"] == {key: "${{ secrets." + key + " }}" for key in names}


def test_release_requires_full_production_graph() -> None:
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    review_flow = graph["flows"]["review"]
    release_flow = graph["flows"]["release"]
    assert review_flow["dag"] == "quality"
    assert release_flow["dag"] == "production"
    assert review_flow["selection"] == "selective"
    assert release_flow["selection"] == "full"
    assert release_flow["nodes"]["accept"]["after-required"] is True


def test_train_admits_full_graph_before_building_images() -> None:
    review = yaml.safe_load((ROOT / "quality-graph.yml").read_text())["jobs"]
    main = yaml.safe_load((ROOT / "github-release.yml").read_text())
    assert main["on"]["repository_dispatch"] == {"types": ["monori-release"]}
    assert main["concurrency"] == {"group": "monori-release", "cancel-in-progress": False}
    assert "github.actor == 'alchemmist'" in main["jobs"]["qg-admit"]["if"]
    assert main["on"]["workflow_dispatch"]["inputs"]["operation"]["default"] == "release"
    assert not (ROOT / "quality-graph-push.yml").exists()
    assert not (ROOT / "quality-graph-push-check.yml").exists()
    jobs = main["jobs"]
    checks = {name for name, job in review.items() if "QG_OPERATION_ID" in job.get("env", {})}
    assert review.keys() - checks == {"qg_paths"}
    review_only = {"pr-size", "jscpd", "rust-code-analysis"}
    assert {"python-mutation", "web-mutation"}.isdisjoint(review.keys() | jobs.keys())
    assert review_only <= checks
    assert review_only.isdisjoint(jobs)
    checks -= review_only
    assert "browser-changed" in review["qg_paths"]["outputs"]
    assert jobs["qg-admit"]["concurrency"]["cancel-in-progress"] is False
    assert jobs["qg-admit"]["permissions"] == {
        "actions": "read",
        "contents": "read",
        "deployments": "read",
    }
    for key in (
        "commissioning",
        "candidate",
        "publish",
        "dev",
        "downstream",
        "production-maintenance",
    ):
        del jobs[key]
    del jobs["qg-admission-result"]
    assert jobs["workflow-graph"]["needs"] == ["qg-admit", "commissioning", "qg-admission-result"]
    jobs["workflow-graph"]["needs"].remove("qg-admission-result")
    jobs["workflow-graph"]["needs"].remove("commissioning")
    advisory = {"frontend-budgets", "visual-regression"}
    assert set(jobs["qg-verified"]["needs"]) == jobs.keys() - {"qg-verified"} - advisory
    for key in jobs.keys() - {"qg-admit"}:
        assert "qg-admit" in jobs[key]["needs"]
        assert "needs.qg-admit.outputs.reason == 'admitted'" in jobs[key]["if"]
    jobs = {key: job for key, job in jobs.items() if key not in {"qg-admit", "qg-verified"}}
    for job in jobs.values():
        job["needs"].remove("qg-admit")
        assert job["env"]["QG_BASE_SHA"] == "${{ needs.qg-admit.outputs.base }}"
        assert job["env"]["QG_HEAD_SHA"] == "${{ github.sha }}"
    assert set(jobs) == checks | {"frontend-budgets", "coverage-full", "accept", "image"}
    assert {node for node, job in jobs.items() if not job.get("needs")} == {"workflow-graph"}
    for node in checks:
        check = review[node]
        assert jobs[node]["env"]["QG_OPERATION_ID"] == check["env"]["QG_OPERATION_ID"]
        if "BASE" in check["env"]:
            assert "QG_BASE_SHA" in str(jobs[node]["steps"])
    producers = {
        step["with"]["name"]: node
        for node in checks
        for step in jobs[node]["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact@")
    }
    for node in checks - {"workflow-graph"}:
        artifacts = {
            producers[step["with"]["name"]]
            for step in jobs[node]["steps"]
            if step.get("uses", "").startswith("actions/download-artifact@")
        }
        assert set(jobs[node]["needs"]) == (artifacts or {"workflow-graph"}), node
    assert set(jobs["python-coverage"]["needs"]) == {
        "python-pytest-unit",
        "python-pytest-integration",
    }
    assert set(jobs["web-coverage"]["needs"]) == {"web-vitest-unit", "web-vitest-components"}
    assert set(jobs["accept"]["needs"]) == (checks - {"visual-regression"}) | {"coverage-full"}
    assert jobs["image"]["needs"] == ["accept"]
    coverage = jobs["coverage-full"]["steps"]
    assert set(jobs["coverage-full"]["needs"]) == {"python-coverage", "web-coverage"}
    assert {"run": "make coverage-baseline"} in coverage
    assert any(
        step.get("uses", "").startswith("actions/cache/save@")
        and step["with"]["key"] == "coverage-baseline-v1-${{ github.sha }}"
        for step in coverage
    )


def test_release_consumes_images_from_successful_main_run() -> None:
    main = yaml.safe_load((ROOT / "github-release.yml").read_text())
    release = yaml.safe_load((ROOT / "github-release.yml").read_text())
    assert main["name"] == "Release"
    assert main["run-name"].endswith("|| 'Release' }} ${{ inputs.main_sha || github.sha }}")
    assert main["on"]["workflow_dispatch"]["inputs"]["main_sha"]["type"] == "string"
    assert set(release["on"]) == {"repository_dispatch", "workflow_dispatch"}
    assert not (ROOT / "quality-graph-train.yml").exists()
    assert not (ROOT / "release-watch.yml").exists()
    jobs = release["jobs"]
    publish = jobs["publish"]
    candidate = jobs["candidate"]
    assert candidate["needs"] == ["qg-verified", "qg-admission-result", "commissioning"]
    assert "needs.qg-verified.result == 'success'" in candidate["if"]
    assert "github.run_attempt == 1" in candidate["if"]
    assert "github.repository == 'alchemmist/monori'" in jobs["qg-admit"]["if"]
    assert publish["needs"] == "candidate"
    assert "needs.candidate.result == 'success'" in publish["if"]
    [checkout] = [
        step for step in publish["steps"] if step.get("uses", "").startswith("actions/checkout@")
    ]
    assert any(
        step.get("uses", "").startswith("actions/upload-artifact@")
        and step["with"]["name"] == "${{ env.QG_ARTIFACT }}"
        for step in main["jobs"]["image"]["steps"]
    )
    sha = "${{ github.sha }}"
    assert checkout["with"]["ref"] == "${{ github.sha }}"
    assert "recover-images" not in str(release)
    assert "github.ref_protected" in candidate["if"]
    assert "--immutable-only" in str(publish["steps"])
    assert "steps.source.outputs.artifact" in str(publish["steps"])
    assert "sha256sum -c" in str(publish["steps"])
    assert "inputs.migration_reviewed" in jobs["production-maintenance"]["if"]
    jobs = yaml.safe_load((ROOT / "release-downstream.yml").read_text())["jobs"]
    assert jobs["promote"]["needs"] == ["prestable", "soak"]
    gate = jobs["promote"]["if"]
    assert "||" not in gate
    assert "skipped" not in gate
    assert "vars.MONORI_STAGED" in str(jobs["migrate"]["steps"][0])
    assert "github.workflow_ref" in gate
    assert "github.run_attempt == inputs.attempt" in gate
    assert "needs.prestable.result == 'success'" in gate
    assert jobs["github-release"]["needs"] == ["promote", "mobile-plan"]
    promote = jobs["promote"]["steps"][-1]
    assert promote["env"]["SOURCE_SHA"] == sha
    assert promote["env"]["BASE_SHA"] == "${{ inputs.base }}"
    assert "deployment.py release" in promote["run"]
    assert jobs["promote"]["permissions"]["deployments"] == "write"


def test_baseline_reuses_checked_reports_without_rebuilding_the_project() -> None:
    jobs = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    steps = jobs["coverage-full"]["steps"]
    downloads = {
        step["with"]["name"]: Path(step["with"]["path"])
        for step in steps
        if step.get("uses", "").startswith("actions/download-artifact@")
    }
    assert set(downloads) == {"python-coverage-summary", "web-coverage-summary"}
    for stack, target, report in (
        ("python", "backend", "server/coverage.json"),
        ("web", "frontend", "web/coverage/coverage-summary.json"),
    ):
        gate = jobs[f"{stack}-coverage"]["steps"]
        name = f"{stack}-coverage-summary"
        [upload] = [step for step in gate if step.get("with", {}).get("name") == name]
        assert upload["uses"].startswith("actions/upload-artifact@")
        assert upload["with"]["if-no-files-found"] == "error"
        assert upload["with"]["path"] == report
        assert downloads[name] / Path(report).name == Path(report)
        assert any(
            f"coverage-{target}-diff" in step.get("run", "") for step in gate[: gate.index(upload)]
        )
    commands = [step["run"] for step in steps if "run" in step]
    assert not any("-merge" in cmd or "setup-quality-graph" in cmd for cmd in commands)
    assert not any("setup-node" in step.get("uses", "") for step in steps)


def test_mutation_sandbox_delivers_quality_graph() -> None:
    """
    Assert the mutation sandbox delivers qg.yaml to the mutmut cwd.

    The release test parses qg.yaml relative to the pytest cwd, which is
    the mutants/ directory when mutmut runs the suite (m-back stats ran
    there), so the staged sandbox and mutmut's also_copy must deliver the
    file to that real cwd. Checking availability in the actual cwd covers
    the staged copy and the also_copy entry without pinning script text.
    """
    assert Path("qg.yaml").is_file()


def test_shared_schema_migration_precedes_prestable() -> None:
    jobs = yaml.safe_load((ROOT / "release-downstream.yml").read_text())["jobs"]
    access = jobs["prestable-access"]
    assert access["environment"] == {"name": "prestable", "deployment": False}
    assert access["permissions"] == {}
    [step] = access["steps"]
    assert step["env"] == {
        "PRODUCTION_READ": "${{ secrets.ARGOCD_MONORI_TOKEN != '' }}",
        "STAGE_READ": "${{ secrets.PRESTABLE_ARGO_READ_TOKEN != '' }}",
        "STAGE_WRITE": "${{ secrets.PRESTABLE_GITOPS_KEY != '' }}",
    }
    for key in step["env"]:
        assert f'test "${key}" = true ||' in step["run"]
    migrate = jobs["migrate"]
    assert migrate["needs"] == ["prestable-access", "mobile-gate"]
    assert "needs.mobile-gate.result == 'success'" in migrate["if"]
    assert "needs.prestable-access.result == 'success'" in migrate["if"]
    assert migrate["environment"] == {"name": "production-auto", "deployment": False}
    assert migrate["permissions"]["deployments"] == "read"
    assert "migrate.py" in migrate["steps"][-1]["run"]
    assert "MIGRATION_URL" not in str(migrate)
    assert jobs["prestable"]["needs"] == "migrate"
    assert "needs.migrate.result == 'success'" in jobs["prestable"]["if"]


def split_jobs[T](jobs: dict[str, T]) -> tuple[dict[str, T], dict[str, T]]:
    """Partition the generated graph and privileged consumers without filtering unknown jobs."""
    stages = {
        "commissioning",
        "candidate",
        "publish",
        "dev",
        "downstream",
        "production-maintenance",
    }
    return {k: v for k, v in jobs.items() if k not in stages}, {k: jobs[k] for k in stages}


def test_socrat_runner_routing() -> None:
    push = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    review = yaml.safe_load((ROOT / "quality-graph.yml").read_text())["jobs"]
    guard = (
        "(github.event_name == 'repository_dispatch' || github.event_name == 'workflow_dispatch') "
        "&& github.ref == 'refs/heads/main' && github.ref_protected"
    )
    portable = "${{ " + guard + " && " + SOCRAT_ROUTE + " }}"
    admission = push["qg-admit"]["if"]
    assert "github.ref_protected" in admission
    assert (
        "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"
        in admission
    )
    assert "github.workflow_sha == github.sha" in admission
    assert push["qg-admission-result"]["needs"] == ["qg-admit"]
    protected_pool = "${{ " + SOCRAT_ROUTE + " }}"
    overrides = {
        "qg-admit": protected_pool,
        "qg-admission-result": "ubuntu-latest",
        "qg-verified": "ubuntu-latest",
        "image": "ubuntu-latest",
        "docs-links": "ubuntu-latest",
        "frontend-budgets": "ubuntu-24.04",
        "test-slow": "ubuntu-latest",
        "frontend-performance": "ubuntu-latest",
        "visual-regression": "ubuntu-24.04-arm",
    }
    assert overrides.keys() <= push.keys()
    push, _ = split_jobs(push)
    for key, job in push.items():
        assert job["runs-on"] == overrides.get(key, portable), key
    for job in review.values():
        if "monori-main" in job["runs-on"]:
            assert job["runs-on"] == portable.replace("'repository_dispatch'", "'schedule'")


def test_release_runner_routing() -> None:
    push = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    _, release = split_jobs(push)
    assert [release.pop(key)["runs-on"] for key in ("commissioning", "candidate")] == [
        "ubuntu-latest"
    ] * 2
    dev = release.pop("dev")
    assert dev["uses"] == "./.github/workflows/release-dev.yml"
    assert dev["needs"] == ["candidate", "publish"]
    assert dev["if"] == "success() && needs.publish.result == 'success'"
    workflow = yaml.safe_load((ROOT / "release-dev.yml").read_text())
    assert workflow["concurrency"] == {"group": "monori-release-dev", "queue": "max"}
    browser = workflow["jobs"]["browser"]
    assert browser["environment"] == {"name": "dev-browser", "deployment": False}
    [runner] = [step for step in browser["steps"] if step.get("id") == "browser"]
    assert runner["env"]["DEV_BROWSER_COOKIE"] == "${{ secrets.DEV_BROWSER_COOKIE }}"
    assert str(browser).lower().count("secrets") == 1
    assert browser["strategy"] == {"fail-fast": True, "matrix": {"shard": [1, 2]}}
    assert workflow["jobs"]["accept"]["needs"] == ["deploy", "browser"]
    downstream = release.pop("downstream")
    assert downstream["uses"] == "./.github/workflows/release-downstream.yml"
    release.update(yaml.safe_load((ROOT / "release-downstream.yml").read_text())["jobs"])
    for name in ("prestable-access", "mobile-plan", "mobile-gate", "migrate"):
        assert release.pop(name)["runs-on"] == "ubuntu-latest"
    prestable = release.pop("prestable")
    assert prestable["environment"] == {"name": "prestable", "deployment": False}
    assert "playwright" not in str(prestable).lower()
    soak = release.pop("soak")
    assert soak["needs"] == "prestable"
    assert soak["permissions"] == {}
    assert soak["environment"] == {"name": "production-soak", "deployment": False}
    assert "secrets." not in str(soak)
    assert "needs.soak.result == 'success'" in release["promote"]["if"]
    maintenance = release.pop("production-maintenance")
    assert maintenance["environment"] == {"name": "production", "deployment": False}
    for optional in ("android-confirm", "release-complete"):
        release.pop(optional)
    build = release.pop("android-build")
    assert build["uses"] == "./.github/workflows/android.yml"
    assert build["permissions"] == {"contents": "read"}
    assert "secrets" not in build
    android = release.pop("android-publish")
    assert android["needs"] == ["github-release", "android-build"]
    assert android["uses"] == "./.github/workflows/android-publish.yml"
    assert "secrets" not in android
    android = yaml.safe_load((ROOT / "android-publish.yml").read_text())["jobs"]["sign"]
    assert android["runs-on"] == "ubuntu-24.04"
    assert android["environment"] == {"name": "android-production", "deployment": False}
    assert "github.ref_protected" in android["if"]
    assert "github.workflow_ref" in android["if"]
    assert "sha256sum --check" in str(android["steps"])
    for key, job in release.items():
        assert job["runs-on"] == "${{ " + SOCRAT_ROUTE + " }}"
        name = "production-auto" if key == "promote" else "socrat-main"
        assert job["environment"] == {"name": name, "deployment": False}


def test_pinned_release_survives_fast_forward_but_rejects_rewritten_history(tmp_path: Path) -> None:
    jobs = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    prepare, resolve, upload, lease = jobs["qg-admit"]["steps"]
    assert resolve["env"]["MAIN_SHA"] == "${{ inputs.main_sha }}"
    assert resolve["env"]["OPERATION"] == "${{ inputs.operation }}"
    assert prepare["if"] == "runner.environment == 'self-hosted'"
    assert "uses" not in prepare
    setup = prepare["run"]
    assert 'cd "$RUNNER_TEMP"' in setup
    assert "github.com/cli/cli/releases/download/" in setup
    assert setup.index("sha256sum -c -") < setup.index("tar -xzf")
    assert "GITHUB_WORKSPACE" not in setup
    assert "git checkout" not in setup
    assert "if" not in upload
    assert lease["if"] == "steps.resolve.outputs.reason == 'admitted'"
    stub = """
export GITHUB_REPOSITORY=alchemmist/monori GITHUB_REF_NAME=main GITHUB_SHA=$1
export GITHUB_OUTPUT=outputs GITHUB_STEP_SUMMARY=summary
export MAIN_SHA=$4 OPERATION=$5
branch_response=$2
compare_response=$3
gh() {
  if [[ $2 == */branches/main ]]; then echo "$branch_response";
  elif [[ $2 == */compare/* ]]; then echo "$compare_response";
  elif [[ $2 == *"ref=$GITHUB_SHA" ]]; then touch fetched; return 42;
  else return 99; fi
}
"""
    head = "a" * 40
    for protected, sha, requested, operation, code in (
        (False, head, head, "release", 1),
        (True, "bad", head, "release", 1),
        (True, "c" * 40, head, "release", 1),
        (True, "b" * 40, head, "release", 42),
        (True, head, "", "release", 42),
        (True, head, "", "dev", 42),
        (True, head, head, "release", 42),
        (True, head, head, "dev", 1),
        (True, head, "d" * 40, "release", 1),
        (True, head, "*", "release", 1),
        (True, head, head.upper(), "release", 1),
    ):
        response = json.dumps({"protected": protected, "commit": {"sha": sha}})
        comparison = json.dumps(
            {"status": "ahead", "merge_base_commit": {"sha": head if sha != "c" * 40 else sha}}
        )
        (tmp_path / "fetched").unlink(missing_ok=True)
        result = SubprocessExecutor().run(
            (
                "bash",
                "-c",
                stub + resolve["run"],
                "admission",
                head,
                response,
                comparison,
                requested,
                operation,
            ),
            str(tmp_path),
            10,
        )
        assert result.returncode == code, result.output
        assert (tmp_path / "fetched").exists() == (code == 42)
        output = tmp_path / "outputs"
        assert not output.exists()


def test_downstream_lock_covers_all_writers_and_notes() -> None:
    release = yaml.safe_load((ROOT / "github-release.yml").read_text())
    assert release["concurrency"]["cancel-in-progress"] is False
    assert release["concurrency"]["group"] == "monori-release"
    jobs = release["jobs"]
    downstream = jobs["downstream"]
    assert downstream["needs"] == ["candidate", "publish", "dev"]
    assert "needs.dev.result == 'success'" in downstream["if"]
    assert downstream["with"]["manifest"] == "${{ needs.publish.outputs.manifest }}"
    hotfix = yaml.safe_load((ROOT / "hotfix.yml").read_text())["jobs"]
    lock = {"group": "monori-production-write", "queue": "max"}
    assert downstream["concurrency"] == jobs["production-maintenance"]["concurrency"] == lock
    assert any(job.get("concurrency") == lock for job in hotfix.values())
    inner = yaml.safe_load((ROOT / "release-downstream.yml").read_text())
    assert set(inner["jobs"]) == {
        "prestable-access",
        "mobile-plan",
        "mobile-gate",
        "migrate",
        "prestable",
        "soak",
        "promote",
        "github-release",
        "android-build",
        "android-publish",
        "android-confirm",
        "release-complete",
    }
    assert "concurrency" not in str(inner)


def test_commissioning_fails_before_publication(tmp_path: Path) -> None:

    jobs = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    job = jobs["commissioning"]
    assert job["needs"] == ["qg-admit"]
    assert job["permissions"] == {}
    assert job["environment"]["deployment"] is False
    assert "'qg-admission' || 'production-auto'" in job["environment"]["name"]
    assert (
        "github.event_name == 'repository_dispatch' || inputs.operation == 'release'"
        in jobs["downstream"]["if"]
    )
    assert "secrets." not in str(job)
    dev, step = job["steps"]
    assert "inputs.operation == 'dev'" in dev["if"]
    assert "inputs.operation != 'dev'" in step["if"]
    base, head = "a" * 40, "b" * 40
    pair = f"{base}:{head}"
    for flag, approval, expected in [("", pair, 1), ("enabled", "", 1), ("enabled", pair, 0)]:
        result = SubprocessExecutor().run(
            (
                "env",
                "-i",
                f"STAGED={flag}",
                f"BASE={base}",
                f"PAIR={approval}",
                f"GITHUB_SHA={head}",
                "GITHUB_STEP_SUMMARY=summary",
                "bash",
                "-c",
                step["run"],
            ),
            str(tmp_path),
            10,
        )
        assert result.returncode == expected


def test_codeql_fails_fast_without_cancelling_advisory_preview_evidence() -> None:
    jobs = yaml.safe_load((ROOT / "codeql.yml").read_text())["jobs"]
    assert jobs["analyze"]["strategy"]["fail-fast"] is True
    assert jobs["result"]["needs"] == ["select", "analyze"]
    assert 'test "$ANALYSIS" = success' in jobs["result"]["steps"][0]["run"]
    evidence = yaml.safe_load((ROOT / "pr-beta.yml").read_text())["jobs"]["evidence"]
    assert evidence["strategy"]["fail-fast"] is False
    assert "advisory" in evidence["name"]


def test_failed_mandatory_checks_block_release_but_not_advisory_evidence() -> None:
    jobs = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    advisory = {
        name
        for name, op in graph["operations"].items()
        if op.get("policy", {}).get("blocking") is False
    }
    assert advisory == {"visual-regression", "frontend-budgets"}
    for gate in ("accept", "qg-verified"):
        assert advisory.isdisjoint(jobs[gate]["needs"])
        assert "frontend-performance" in jobs[gate]["needs"]
    assert {name for name, job in jobs.items() if job.get("continue-on-error")} == advisory
    for gate in ("accept", "image", "qg-verified"):
        assert jobs[gate]["if"].startswith("success() && ")
        assert "||" not in jobs[gate]["if"]


def test_retry_marker_requires_a_failed_transfer_on_a_pinned_dispatch() -> None:
    jobs = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    steps = jobs["publish"]["steps"]
    [marker] = [step for step in steps if step.get("name") == "Transient registry failure"]
    assert marker["run"] == "exit 1"
    assert marker["if"].startswith("failure() && !cancelled() && inputs.main_sha != '' &&")
    for name in ("harbor", "mirror"):
        assert f"steps.{name}.outcome == 'failure'" in marker["if"]
        assert f"steps.{name}.outputs.transient == 'true'" in marker["if"]
    assert not any(step.get("continue-on-error") for step in steps)
    [source] = [step for step in steps if step.get("id") == "source"]
    assert source["env"]["MAIN_SHA"] == "${{ inputs.main_sha }}"
