# Copyright (c) 2026
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import pytest
import yaml

from monori.ci.lib.flaky_tests import SubprocessExecutor

type StringSetFunction = Callable[[*tuple[str, ...]], set[str]]


def test_python_gates_run_inside_the_locked_uv_environment() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/quality-graph.yml").read_text())

    for node_id in ("triple-quotes", "suppressions", "object-annotations", "time-bombs"):
        command = next(
            step["run"]
            for step in workflow["jobs"][node_id]["steps"]
            if step.get("id") == "quality-command"
        )
        assert command.startswith("uv run --locked --group quality-graph qg-python-")

    color_command = next(
        step["run"]
        for step in workflow["jobs"]["hardcoded-colors"]["steps"]
        if step.get("id") == "quality-command"
    )
    assert color_command.startswith(
        "uv run --locked --group quality-graph --group ci python -m "
        "monori.ci.quality_graph.checks.hardcoded_colors"
    )
    collect = next(
        step
        for step in workflow["jobs"]["hardcoded-colors"]["steps"]
        if step.get("id") == "quality-result"
    )
    assert collect["with"]["adapter"] == "native"
    assert collect["with"]["report-path"] == "reports/hardcoded-colors.json"


def test_mfk_parity_installs_its_managed_interpreter_before_building_the_wheel() -> None:
    for workflow in ("quality-graph", "github-release"):
        jobs = yaml.safe_load(Path(f".github/workflows/{workflow}.yml").read_text())["jobs"]
        steps = jobs["mfk-parity"]["steps"]
        command = next(step["run"] for step in steps if step.get("id") == "quality-command")
        assert (
            command.index("uv python install 3.15")
            < command.index("interpreter=$(uv python find --managed-python 3.15)")
            < command.index('make MFK_PYTHON="$interpreter" mfk-parity-check')
        ), workflow


def test_mutation_and_performance_inputs_are_available() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/quality-graph.yml").read_text())

    setup = workflow["jobs"]["frontend-performance"]["steps"]
    assert {
        "run": "npx playwright install --with-deps chromium",
        "working-directory": "tools/frontend-perf",
    } in setup
    makefile = Path("Makefile").read_text()
    assert "common '*.py'" not in makefile


def _routing_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[set[str], StringSetFunction]:
    executor = SubprocessExecutor()

    def git(*args: str) -> set[str]:
        result = executor.run(("git", *args), str(tmp_path), 10)
        assert result.returncode == 0, result.output
        return set(result.output.splitlines())

    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(key, raising=False)
    git("init", "--quiet")
    paths = {
        "server/fixtures/story.py",
        "web/playwright.household.config.ts",
        "web/e2e/ledger.household.ts",
        "README.md",
        "docs/design.md",
        "server/app/api.py",
        "web/src/page.tsx",
        "kernel/src/lib.rs",
        "server/postgres/data.sql",
        "Makefile",
        "qg.yaml",
        "scripts/setup-mfk.sh",
        "scripts/maintainability.py",
        "pyproject.toml",
        "renovate.json",
        "server/tests/unit/test_api.py",
        "web/src/api.test.ts",
        "web/src/components/Panel.test.tsx",
        "web/e2e/visual/baselines/light/dashboard.png",
        "web/playwright.visual.config.ts",
        "web/e2e/login.spec.ts",
        "tools/frontend-perf/config.json",
        "deploy/Dockerfile.front",
        "web/vite.config.ts",
        "web/README.md",
        "web/e2e/fixtures/template-workbook.xlsx",
        "scripts/verify_migration.py",
        "scripts/migration_ledger.py",
        "server/app/sqlite_schema.py",
        "server/schema.sql",
        "server/schema/ledger.sql",
        "server/migrations/versions/0001_base.py",
        "server/postgres/grants/0023.sql",
        "server/pyproject.toml",
        "common/json_values.py",
        "docs/data-model.md",
        "mfk/bindings/python/src/lib.rs",
        "mfk/bindings/wasm/src/lib.rs",
        "mfk/cli/src/main.rs",
        "mfk/tests/laws.smt2",
        "mfk/tests/scenarios/legacy.json",
        "mfk/tests/scenarios/refunds.json",
        "mfk/tests/scenarios/snapshots.json",
        "mfk/README.md",
        "Cargo.lock",
        "ci/tests/test_public_quality_graph.py",
        "scripts/pgtests/run.sh",
        "scripts/frontend-perf.sh",
        "android/mobile/src-tauri/gen/android/app/build.gradle.kts",
        ".github/workflows/check.yml",
        "web/src/theme.css",
        "web/src/pages/budget.css",
        "web/package.json",
        "tools/frontend-perf/package.json",
        ".npmrc",
    }
    for path in paths:
        fixture = tmp_path / path
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.touch()
    return paths, git


@pytest.fixture(scope="module")
def selected(tmp_path_factory: pytest.TempPathFactory) -> StringSetFunction:
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    nodes = graph["dags"]["quality"]
    tmp_path = tmp_path_factory.mktemp("routing")
    with pytest.MonkeyPatch.context() as monkeypatch:
        paths, git = _routing_repository(tmp_path, monkeypatch)
        matches = {
            name: git(
                "ls-files",
                "--others",
                "--",
                *(f":(top,glob){pattern}" for pattern in node["condition"]["changed"]),
            )
            for name, node in nodes.items()
            if node.get("type") == "decision"
        }

    def evaluate(*changed: str) -> set[str]:
        assert set(changed) <= paths
        active: set[str] = set()
        for name, node in nodes.items():
            join = any if node.get("join") == "active" else all
            if not join(edge in active for edge in node.get("needs", [])):
                continue
            if name in matches:
                port = "true" if matches[name].intersection(changed) else "false"
                active.add(f"{name}.{port}")
            else:
                active.add(name)
        return active.intersection(nodes)

    return evaluate


def test_css_selects_tests_and_delivery_without_code_gates(selected: StringSetFunction) -> None:
    expected = {
        "fixture-contract",
        "workflow-graph",
        "file-size",
        "pr-size",
        "audit-secrets",
        "prettier",
        "spell",
        "web-stylelint",
        "hardcoded-colors",
        "rounded-left-accent",
        "wasm-build",
        "web-vitest-unit",
        "web-vitest-components",
        "test-slow",
        "visual-regression",
        "build",
        "bundle-size",
        "frontend-performance",
    }
    for css in ("web/src/theme.css", "web/src/pages/budget.css"):
        assert selected(css) == expected
        for other in (
            "web/src/page.tsx",
            "server/app/api.py",
            "web/package.json",
            "kernel/src/lib.rs",
            "README.md",
        ):
            assert expected | selected(other) <= selected(css, other)
        assert "web-mutation" not in selected(css, "server/app/api.py")
        assert "python-pytest-unit" in selected(css, "server/app/api.py")
        assert {"web-typescript", "web-coverage", "web-mutation"} <= selected(
            css, "web/src/page.tsx"
        )


def test_npm_audits_follow_their_own_inputs(selected: StringSetFunction) -> None:
    audits = {"audit-web", "audit-perf"}
    assert selected("web/package.json") & audits == {"audit-web"}
    assert selected("tools/frontend-perf/package.json") & audits == {"audit-perf"}
    assert audits <= selected(".npmrc")


def test_selective_routes_preserve_cross_domain_checks(selected: StringSetFunction) -> None:
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    nodes = graph["dags"]["quality"]
    browser = {"test-slow", "frontend-performance", "visual-regression"}
    assert graph["operations"]["visual-regression"]["policy"]["blocking"] is False
    for path in ("web/e2e/visual/baselines/light/dashboard.png", "web/playwright.visual.config.ts"):
        assert "visual-regression" in selected(path)
    for path in (
        "server/app/api.py",
        "web/src/page.tsx",
        "kernel/src/lib.rs",
        "docs/design.md",
        "deploy/Dockerfile.front",
        "web/vite.config.ts",
    ):
        assert browser <= selected(path)
        assert "flaky-tests" not in selected(path)
    for path in (
        "server/tests/unit/test_api.py",
        "web/src/api.test.ts",
        "web/src/components/Panel.test.tsx",
        "web/e2e/login.spec.ts",
    ):
        assert "flaky-tests" in selected(path)
    assert browser.isdisjoint(selected("server/tests/unit/test_api.py"))
    assert (browser | {"flaky-tests"}).isdisjoint(selected("renovate.json"))
    mixed = selected("server/tests/unit/test_api.py", "web/src/page.tsx")
    assert browser | {"flaky-tests", "type-casts"} <= mixed
    assert {"ci-unit", "jscpd", "rust-code-analysis"} <= selected("scripts/maintainability.py")
    assert {"type-casts", "jscpd", "rust-code-analysis"} <= selected("web/src/page.tsx")
    web_only = selected("web/README.md")
    assert {"docs-links", "lint-md"} <= web_only
    assert (browser | {"build", "bundle-size"}).isdisjoint(web_only)
    assert "build" not in selected("server/app/api.py")
    docs = selected("README.md")
    assert {"docs-links", "lint-md", "spell", "prettier"} <= docs
    assert "bundle-size" in selected("docs/design.md")
    assert not docs.intersection({"rust-clippy", "python-pytest-unit", "build", "test-slow"})
    assert {"python-ruff", "python-pytest-integration", "python-mutation"} <= selected(
        "server/app/api.py"
    )
    assert "web-eslint" not in selected("server/app/api.py")
    assert {"web-eslint", "web-typescript", "web-mutation", "bundle-size"} <= selected(
        "web/src/page.tsx"
    )
    assert {"mfk-parity", "rust-clippy", "python-pytest-unit", "web-vitest-unit"} <= selected(
        "kernel/src/lib.rs"
    )
    assert {"postgres-finance", "lint-sql-postgres"} <= selected("server/postgres/data.sql")
    for path in ("Makefile", "qg.yaml", "scripts/setup-mfk.sh", "pyproject.toml"):
        assert selected(path) == set(nodes).intersection(graph["operations"])


@pytest.mark.parametrize(
    ("path", "required", "excluded"),
    [
        (
            "server/app/api.py",
            "python-mutation python-coverage postgres-finance test-slow jscpd rust-code-analysis",
            "lint-sql-general lint-sql-postgres lint-docs audit-deps-py",
        ),
        (
            "server/tests/unit/test_api.py",
            "python-ruff python-pytest-unit python-pytest-integration flaky-tests",
            "python-coverage python-mutation postgres-finance test-slow",
        ),
        (
            "server/pyproject.toml",
            "audit-deps-py python-pytest-unit",
            "python-mutation web-mutation",
        ),
        (
            "common/json_values.py",
            "ci-unit python-pytest-unit python-mutation",
            "rust-clippy web-mutation",
        ),
        (
            "server/schema.sql",
            (
                "lint-sql-general lint-docs python-pytest-unit "
                "python-pytest-integration postgres-finance test-slow"
            ),
            "lint-sql-postgres python-mutation python-ruff",
        ),
        (
            "server/migrations/versions/0001_base.py",
            "python-ruff python-pytest-unit postgres-finance test-slow",
            "lint-sql-general lint-docs lint-sql-postgres python-mutation",
        ),
        (
            "server/postgres/grants/0023.sql",
            "lint-sql-postgres postgres-finance",
            "lint-sql-general lint-docs python-pytest-unit test-slow",
        ),
        (
            "scripts/pgtests/run.sh",
            "shellcheck postgres-finance",
            "lint-sql-general web-vitest-unit",
        ),
        ("docs/data-model.md", "lint-docs docs-links build", "postgres-finance rust-clippy"),
        (
            "kernel/src/lib.rs",
            (
                "jscpd rust-code-analysis rust-clippy rust-cargo-replay mfk-parity mfk-compare "
                "python-pytest-integration web-vitest-components test-slow"
            ),
            "python-mutation web-mutation",
        ),
        ("Cargo.lock", "rust-cargo-test mfk-parity wasm-build python-pytest-unit", "web-mutation"),
        (
            "mfk/bindings/python/src/lib.rs",
            "rust-cargo-test mfk-parity python-pytest-unit test-slow",
            "web-vitest-unit wasm-build build",
        ),
        (
            "mfk/bindings/wasm/src/lib.rs",
            "rust-cargo-test mfk-parity mfk-compare web-typescript web-vitest-unit build",
            "python-pytest-unit postgres-finance",
        ),
        (
            "mfk/cli/src/main.rs",
            "rust-cargo-test rust-cargo-replay mfk-parity",
            "web-vitest-unit python-pytest-unit test-slow",
        ),
        ("mfk/tests/laws.smt2", "mfk-proofs", "rust-clippy wasm-build python-pytest-unit"),
        (
            "mfk/tests/scenarios/legacy.json",
            "mfk-compare wasm-build",
            "rust-cargo-replay web-vitest-unit python-pytest-unit",
        ),
        (
            "mfk/tests/scenarios/refunds.json",
            "rust-cargo-replay mfk-parity",
            "web-vitest-unit python-pytest-unit",
        ),
        (
            "mfk/tests/scenarios/snapshots.json",
            "rust-cargo-test rust-cargo-replay mfk-parity",
            "test-slow",
        ),
        ("mfk/README.md", "lint-md docs-links", "rust-clippy python-pytest-unit web-vitest-unit"),
        (
            "ci/tests/test_public_quality_graph.py",
            "python-ruff ci-unit",
            "python-pytest-unit web-vitest-unit test-slow",
        ),
        (
            "scripts/frontend-perf.sh",
            "shellcheck frontend-performance",
            "test-slow python-pytest-unit",
        ),
        ("tools/frontend-perf/config.json", "frontend-performance", "test-slow lint-docker"),
        (
            "web/e2e/fixtures/template-workbook.xlsx",
            "test-slow",
            "frontend-performance web-vitest-unit",
        ),
        ("android/mobile/src-tauri/gen/android/app/build.gradle.kts", "ci-unit", "test-slow"),
        (".github/workflows/check.yml", "lint-yaml lint-actions ci-unit", "test-slow lint-docker"),
    ],
)
def test_domain_routes(
    selected: StringSetFunction, path: str, required: str, excluded: str
) -> None:
    active = selected(path)
    assert set(required.split()) <= active
    assert active.isdisjoint(excluded.split())
    for other in (
        "web/src/theme.css",
        "server/schema.sql",
        "server/schema/ledger.sql",
        "kernel/src/lib.rs",
        "server/app/api.py",
    ):
        assert active | selected(other) == selected(path, other)


def test_pr_publisher_coalesces_completion_events_with_scheduled_recovery() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/quality-graph-publish.yml").read_text())
    triggers = workflow["on"]
    assert triggers["workflow_run"] == {"workflows": ["Quality Graph"], "types": ["completed"]}
    assert triggers["schedule"]
    assert "workflow_dispatch" in triggers
    concurrency = workflow["jobs"]["publish"]["concurrency"]
    assert concurrency == {"group": "quality-graph-reconcile", "cancel-in-progress": False}


def test_review_batches_changed_paths_without_dropping_checks() -> None:
    nodes = yaml.safe_load(Path("qg.yaml").read_text())["dags"]["quality"]
    jobs = yaml.safe_load(Path(".github/workflows/quality-graph.yml").read_text())["jobs"]
    decisions = {name for name, node in nodes.items() if "changed" in node.get("condition", {})}
    assert set(jobs["qg_paths"]["outputs"]) == decisions
    assert set(jobs) == (set(nodes) - decisions) | {"qg_paths"}


def test_review_graph_has_one_entry_and_staged_branches() -> None:
    nodes = yaml.safe_load(Path("qg.yaml").read_text())["dags"]["quality"]
    assert [key for key, node in nodes.items() if not node.get("needs")] == ["workflow-graph"]
    upstream: dict[str, set[str]] = {}
    for key, node in nodes.items():
        parents = {edge.split(".")[0] for edge in node.get("needs", [])}
        upstream[key] = parents.union(*(upstream[parent] for parent in parents))
    for chain in (
        (
            "python-changed",
            "python-ruff",
            "python-bandit",
            "python-pytest-unit",
            "python-coverage",
            "python-mutation",
        ),
        (
            "web-code-changed",
            "web-eslint",
            "web-knip",
            "web-vitest-components",
            "web-coverage",
            "web-mutation",
        ),
        (
            "prettier",
            "stylesheet-changed",
            "web-stylelint",
            "web-vitest-unit",
            "test-slow",
            "build",
        ),
        ("rust-fmt", "rust-clippy", "rust-cargo-test", "mfk-parity"),
        (
            "web-vitest-unit",
            "browser-changed",
            "test-slow",
            "delivery-changed",
            "build",
            "bundle-size",
        ),
        ("python-pytest-integration", "test-slow", "test-files-changed", "flaky-tests"),
    ):
        for parent, child in pairwise(chain):
            assert parent in upstream[child]


def test_artifact_consumers_wait_for_their_producers() -> None:
    for workflow in ("quality-graph", "github-release"):
        jobs = yaml.safe_load(Path(f".github/workflows/{workflow}.yml").read_text())["jobs"]
        if workflow == "github-release":
            publish = jobs.pop("publish")
            assert publish["needs"] == "candidate"
            assert publish["permissions"]["packages"] == "write"
            assert jobs["candidate"]["needs"] == [
                "qg-verified",
                "qg-admission-result",
                "commissioning",
            ]
            for call in ("dev", "downstream"):
                assert "publish" in jobs[call]["needs"]
                assert jobs[call]["with"]["manifest"] == "${{ needs.publish.outputs.manifest }}"
        producers = {
            step["with"]["name"]: name
            for name, job in jobs.items()
            for step in job.get("steps", [])
            if step.get("uses", "").startswith("actions/upload-artifact@")
        }
        for name, job in jobs.items():
            for step in job.get("steps", []):
                if step.get("uses", "").startswith("actions/download-artifact@"):
                    assert producers[step["with"]["name"]] in job["needs"], name
            assert job.get("permissions", {}).get("packages") != "write"
        eslint = jobs["web-eslint"]["steps"]
        command = next(i for i, step in enumerate(eslint) if step.get("id") == "quality-command")
        assert any(
            step.get("uses", "").startswith("actions/download-artifact@")
            and step["with"]["name"] == "mfk-wasm"
            and step["with"]["path"] == "web/mfk"
            for step in eslint[:command]
        ), workflow
        assert producers["mfk-wasm"] == "wasm-build"
        assert producers["web-vitest-unit"] == "web-vitest-unit"
        assert producers["python-pytest-integration"] == "python-pytest-integration"


def test_compute_probe_is_a_separate_protected_push() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/socrat-compute.yml").read_text())
    graph = yaml.safe_load(Path("ci/compute/qg.yaml").read_text())
    assert workflow["on"] == {
        "push": {
            "branches": ["main"],
            "paths": ["ci/compute/**", ".github/workflows/socrat-compute.yml"],
        }
    }
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert set(workflow["jobs"]) == {"compute-probe"}
    job = workflow["jobs"]["compute-probe"]
    assert job["environment"] == {"name": "socrat-compute", "deployment": False}
    assert job["permissions"] == {"contents": "read"}
    assert job["runs-on"] == "ubuntu-latest"
    command, collect, upload, enforce = job["steps"]
    probe = graph["operations"]["compute-probe"]
    assert (
        command["uses"]
        == probe["uses"]
        == ("alchemmist/socrat-compute@184dd290ec48dc020a51ab2b7a10a5e5e01e5310")
    )
    assert (
        command["with"]
        == probe["with"]
        == {
            "token": "${{ secrets.SOCRAT_COMPUTE_TOKEN }}",
            "template": "mutation",
            "revision": "7b0a95949711c14afd8353eaa9f769d6f34408ad",
            "timeout": "180",
        }
    )
    assert str(workflow).count("secrets.") == 1
    assert collect["with"]["adapter"] == "native"
    assert collect["with"]["report-path"] == "reports/compute.json"
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert enforce["if"] == "always()"


def test_schema_fragments_have_the_same_checks_as_the_base_schema(
    selected: StringSetFunction,
) -> None:
    assert selected("server/schema/ledger.sql") == selected("server/schema.sql")


def test_schema_assembly_and_migration_inspection_routes(selected: StringSetFunction) -> None:
    assert "lint-docs" in selected("server/app/sqlite_schema.py")
    assert selected("scripts/migration_ledger.py") == selected("scripts/verify_migration.py")


def test_every_operation_allows_whole_node_approval() -> None:
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    for name, operation in graph["operations"].items():
        assert operation["policy"]["approvals"]["node"] is True, name


def test_fixture_contract_routing(selected: StringSetFunction) -> None:
    for path in (
        "server/fixtures/story.py",
        "web/playwright.household.config.ts",
        "web/e2e/ledger.household.ts",
        "scripts/pgtests/run.sh",
        "server/postgres/data.sql",
    ):
        assert "fixture-contract" in selected(path)
    assert "fixture-contract" not in selected("README.md")
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    assert "fixture-contract" in graph["dags"]["production"]
