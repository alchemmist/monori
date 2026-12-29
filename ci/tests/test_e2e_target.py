# Copyright (c) 2026
import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from monori.ci.quality_graph.checks.e2e_target import Candidate, Images, Rollout, main, verify

FRONT = "sha256:" + "a" * 64
BACK = "sha256:" + "b" * 64
SYNC = "sha256:" + "c" * 64
SHA = "d" * 40
DEV = Candidate(target="dev", revision=SHA, images=Images(front=FRONT, back=BACK, sync=SYNC))
LIVE = Rollout(
    origin="https://dev.monori.alchemmist.xyz",
    revision=SHA,
    images=DEV.images,
    ready=True,
    sample=1,
    generation="dev:42",
)


def test_preview_binds_pr_and_single_container() -> None:
    preview = Candidate(target="pr-beta", pr=824, revision=SHA, images=DEV.images)
    with pytest.raises(ValueError, match=r"^Kosm serves all components from one preview image$"):
        verify(preview, LIVE)
    images = Images(front=FRONT, back=FRONT, sync=FRONT)
    preview = replace(preview, images=images)
    origin = "https://monori-pr-824.kosm.socrat.alchemmist.xyz"
    live = replace(LIVE, origin=origin, images=images)
    assert verify(preview, live) == origin
    with pytest.raises(ValueError, match=r"^Unexpected or unready E2E route$"):
        verify(replace(preview, pr=825), live)


@pytest.mark.parametrize(
    "origin",
    [
        "https://monori.alchemmist.xyz",
        "https://prestable.monori.alchemmist.xyz",
        "http://localhost:8078",
        "http://dev.monori.alchemmist.xyz",
        LIVE.origin + "@example.org",
        LIVE.origin + ".example.org",
        LIVE.origin + "/api",
        LIVE.origin + "\nOTHER=value",
    ],
)
def test_no_url_override_or_fallback(origin: str) -> None:
    with pytest.raises(ValueError, match=r"^Unexpected or unready E2E route$"):
        verify(DEV, replace(LIVE, origin=origin))


@pytest.mark.parametrize("field", ["front", "back", "sync"])
def test_every_digest_matters(field: str) -> None:
    images = TypeAdapter(Images).validate_json(
        json.dumps(asdict(DEV.images) | {field: "sha256:" + "0" * 64})
    )
    changed = replace(LIVE, images=images)
    with pytest.raises(
        ValueError, match=r"^Live E2E revision or component digest differs from the build$"
    ):
        verify(DEV, changed)
    with pytest.raises(ValueError, match=r"^E2E deployment changed or observation is stale$"):
        verify(DEV, LIVE, replace(changed, sample=2))


def test_stale_unready_or_replaced_rollout() -> None:
    with pytest.raises(ValueError, match="revision"):
        verify(DEV, replace(LIVE, revision="e" * 40))
    with pytest.raises(ValueError, match="unready"):
        verify(DEV, replace(LIVE, ready=False))
    with pytest.raises(ValueError, match=r"^E2E deployment changed or observation is stale$"):
        verify(DEV, LIVE, replace(LIVE, generation="dev:43", sample=2))


@pytest.mark.parametrize(
    "patch",
    [
        {"target": "production"},
        {"target": "prestable"},
        {"pr": True},
        {"pr": 0},
        {"revision": "main"},
        {"images": {"front": FRONT, "back": BACK}},
        {"images": {"front": FRONT, "back": BACK, "sync": "latest"}},
        {"db_host": "unexpected"},
    ],
)
def test_invalid_build_metadata(patch: dict[str, str | int | dict[str, str]]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(Candidate).validate_json(json.dumps(asdict(DEV) | patch))


def test_reject_inconsistent_pr() -> None:
    for candidate in (
        replace(DEV, pr=1),
        replace(DEV, target="pr-beta"),
    ):
        with pytest.raises(ValueError, match=r"^Only PR previews require a pull request number$"):
            verify(candidate, LIVE)


def test_cli_phases(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    build, before, after = (tmp_path / name for name in ("build", "before", "after"))
    build.write_text(json.dumps(asdict(DEV)))
    before.write_text(json.dumps(asdict(LIVE)))
    args = [str(build), str(before)]
    main([*args, "--admit"])
    assert capsys.readouterr().out == f"E2E_BASE_URL={LIVE.origin}\n"
    accept = [*args, "--accept", str(after)]
    after.write_text(json.dumps(asdict(replace(LIVE, sample=2))))
    main(accept)
    assert not capsys.readouterr().out
    stale = "E2E deployment changed or observation is stale"
    for payload, reason in (
        ("private-invalid-input", "Missing or invalid E2E deployment metadata"),
        (before.read_text(), stale),
        (json.dumps(asdict(replace(LIVE, ready=False, sample=2))), stale),
    ):
        after.write_text(payload)
        with pytest.raises(SystemExit) as failure:
            main(accept)
        assert failure.value.code == 2
        captured = capsys.readouterr()
        assert not captured.out
        assert "private-invalid-input" not in captured.err
        assert captured.err.endswith(f"error: {reason}\n")


def test_cli_requires_exactly_one_phase(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    build, before = tmp_path / "build", tmp_path / "before"
    build.write_text(json.dumps(asdict(DEV)))
    before.write_text(json.dumps(asdict(LIVE)))
    for flags in ([], ["--admit", "--accept", str(before)]):
        with pytest.raises(SystemExit) as failure:
            main([str(build), str(before), *flags])
        assert failure.value.code == 2
        captured = capsys.readouterr()
        assert not captured.out
        assert "--admit" in captured.err
        assert "--accept" in captured.err


def test_cli_help_identifies_evidence_files(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    assert help_exit.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "Validate trusted remote E2E rollout evidence before and after Playwright." in help_text
    assert "--accept AFTER" in help_text
    assert "candidate before" in help_text


def test_mismatch_reports_only_changed_hashes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build, before = tmp_path / "build", tmp_path / "before"
    build.write_text(json.dumps(asdict(DEV)))
    changed = replace(LIVE, images=replace(LIVE.images, back=FRONT), generation="private")
    before.write_text(json.dumps(asdict(changed)))
    with pytest.raises(SystemExit) as failure:
        main([str(build), str(before), "--admit"])
    assert failure.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert f"back: candidate={BACK} live={FRONT}" in captured.err
    assert "private" not in captured.err
    assert "sync:" not in captured.err
    assert "front:" not in captured.err
