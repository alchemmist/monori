# Copyright (c) 2027
from pathlib import Path

import yaml

from monori.ci.lib.flaky_tests import SubprocessExecutor


def test_platform_gates_before_shared_migration(tmp_path: Path) -> None:
    workflow = Path(".github/workflows/release-downstream.yml")
    jobs = yaml.safe_load(workflow.read_text())["jobs"]
    for key in ("android-build", "ios-verify"):
        job = jobs[key]
        assert job["needs"] == "mobile-plan"
        assert job["permissions"] == {"contents": "read"}
        assert job["with"] == {"version": "${{ needs.mobile-plan.outputs.version }}"}
        assert "secrets" not in job
    gate = jobs["mobile-gate"]
    assert gate["needs"] == ["mobile-plan", "android-build", "ios-verify"]
    assert "!cancelled()" in gate["if"]
    assert gate["permissions"] == {}
    script = gate["steps"][0]["run"]
    base = {"PLAN": "success", "ANDROID": "", "IOS": "", "APK": "skipped", "ARCHIVE": "skipped"}
    base.update(VERSION="", REQUEST_ANDROID="", REQUEST_IOS="")
    android = {
        "VERSION": "0.0.12",
        "ANDROID": "enabled",
        "APK": "success",
        "EMULATOR": "0.0.12",
        "ARTIFACT": "4",
        "DIGEST": "a" * 64,
    }
    ios = {"VERSION": "0.0.12", "IOS": "enabled", "ARCHIVE": "success", "VERIFIED": "0.0.12"}
    ios.update(IPA="84", IPA_SHA="a" * 64)
    for overrides, ok in [
        ({}, True),
        ({"REQUEST_ANDROID": "enabled"}, False),
        ({"REQUEST_IOS": "enabled", "VERSION": "noop"}, True),
        (android, True),
        (ios, True),
        (android | ios, True),
        ({"PLAN": "failure"}, False),
        (android | {"APK": "skipped"}, False),
        (android | {"EMULATOR": ""}, False),
        (android | {"ARTIFACT": ""}, False),
        (android | {"DIGEST": "bad"}, False),
        (ios | {"ARCHIVE": "cancelled"}, False),
        (ios | {"IPA": ""}, False),
        (ios | {"VERIFIED": "0.0.11"}, False),
    ]:
        env = tuple(f"{key}={value}" for key, value in (base | overrides).items())
        result = SubprocessExecutor().run(
            ("env", "-i", *env, "bash", "-c", script), str(tmp_path), 10
        )
        assert (result.returncode == 0) is ok, overrides


def test_skipped_mobile_ancestors_cannot_hide_missing_promotion(tmp_path: Path) -> None:
    workflow = Path(".github/workflows/release-downstream.yml")
    jobs = yaml.safe_load(workflow.read_text())["jobs"]
    for stage in ("prestable", "soak", "promote", "github-release", "release-complete"):
        assert "!cancelled()" in jobs[stage]["if"]
    script = jobs["release-complete"]["steps"][0]["run"]
    base = dict.fromkeys(("PLAN", "MIGRATION", "SLOT", "SOAK", "PROMOTION", "RELEASE"), "success")
    base.update(
        ANDROID="",
        IOS="",
        VERSION="0.0.12",
        IPA="skipped",
        APK="skipped",
        APK_VERSION="",
        IPA_VERSION="",
    )
    for overrides, ok in [
        ({}, True),
        ({"SLOT": "skipped"}, False),
        ({"SOAK": "skipped"}, False),
        ({"PROMOTION": "skipped"}, False),
        ({"RELEASE": "skipped"}, False),
        ({"ANDROID": "enabled"}, False),
        ({"IOS": "enabled"}, False),
        ({"IOS": "enabled", "IPA": "success", "IPA_VERSION": "0.0.12"}, True),
    ]:
        env = tuple(f"{key}={value}" for key, value in (base | overrides).items())
        result = SubprocessExecutor().run(
            ("env", "-i", *env, "bash", "-c", script), str(tmp_path), 10
        )
        assert (result.returncode == 0) is ok, overrides
