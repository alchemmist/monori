# Copyright (c) 2027
from pathlib import Path

import yaml

from monori.ci.lib.flaky_tests import SubprocessExecutor


def test_platform_gates_before_shared_migration(tmp_path: Path) -> None:
    workflow = Path(".github/workflows/github-release.yml")
    jobs = yaml.safe_load(workflow.read_text())["jobs"]
    assert not list(workflow.parent.glob("ios*.yml"))
    assert "IOS_VERIFY_RELEASE" not in workflow.read_text()
    job = jobs["android-build"]
    assert job["needs"] == "mobile-plan"
    assert job["permissions"] == {"contents": "read"}
    assert job["env"]["VERSION"] == "${{ needs.mobile-plan.outputs.version }}"
    assert "secrets" not in job
    gate = jobs["migrate"]
    assert {"mobile-plan", "android-build", "android-emulator"} <= set(gate["needs"])
    assert "!cancelled()" in gate["if"]
    assert "needs.android-emulator.outputs.verified" in str(gate["steps"][0])
    script = gate["steps"][0]["run"]
    base = {"PLAN": "success", "ANDROID": "", "APK": "skipped", "SMOKE": "skipped"}
    base.update(VERSION="", REQUEST_ANDROID="")
    android = {
        "VERSION": "0.0.12",
        "ANDROID": "enabled",
        "APK": "success",
        "EMULATOR": "0.0.12",
        "SMOKE": "success",
        "ARTIFACT": "4",
        "DIGEST": "a" * 64,
    }
    for overrides, ok in [
        ({}, True),
        ({"REQUEST_ANDROID": "enabled"}, False),
        ({"REQUEST_ANDROID": "enabled", "VERSION": "noop"}, True),
        (android, True),
        ({"PLAN": "failure"}, False),
        (android | {"APK": "skipped"}, False),
        (android | {"EMULATOR": ""}, False),
        (android | {"SMOKE": "failure"}, False),
        (android | {"ARTIFACT": ""}, False),
        (android | {"DIGEST": "bad"}, False),
    ]:
        env = tuple(f"{key}={value}" for key, value in (base | overrides).items())
        result = SubprocessExecutor().run(
            ("env", "-i", *env, "bash", "-c", script), str(tmp_path), 10
        )
        assert (result.returncode == 0) is ok, overrides


def test_skipped_mobile_ancestors_cannot_hide_missing_promotion(tmp_path: Path) -> None:
    workflow = Path(".github/workflows/github-release.yml")
    jobs = yaml.safe_load(workflow.read_text())["jobs"]
    for stage in ("prestable", "soak", "promote", "github-release", "release-complete"):
        assert "!cancelled()" in jobs[stage]["if"]
    script = jobs["release-complete"]["steps"][1]["run"]
    base = dict.fromkeys(("PLAN", "MIGRATION", "SLOT", "SOAK", "PROMOTION", "RELEASE"), "success")
    base.update(
        ANDROID="",
        VERSION="0.0.12",
        APK="skipped",
        APK_VERSION="",
    )
    for overrides, ok in [
        ({}, True),
        ({"SLOT": "skipped"}, False),
        ({"SOAK": "skipped"}, False),
        ({"PROMOTION": "skipped"}, False),
        ({"RELEASE": "skipped"}, False),
        ({"ANDROID": "enabled"}, False),
        ({"ANDROID": "enabled", "APK": "success", "APK_VERSION": "0.0.12"}, True),
    ]:
        env = tuple(f"{key}={value}" for key, value in (base | overrides).items())
        result = SubprocessExecutor().run(
            ("env", "-i", *env, "bash", "-c", script), str(tmp_path), 10
        )
        assert (result.returncode == 0) is ok, overrides
