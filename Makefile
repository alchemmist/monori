API_PORT ?= 8077
COMPOSE ?= $(or $(shell \
	if docker compose version >/dev/null 2>&1 && docker info >/dev/null 2>&1; then \
		echo docker compose; \
	elif podman compose version >/dev/null 2>&1 && podman info >/dev/null 2>&1; then \
		printf 'podman compose'; \
		if podman compose --help 2>&1 | grep -q -- '--in-pod'; then printf ' --in-pod=false'; fi; \
	fi),$(error No working Docker Compose or Podman Compose found; start the engine or set COMPOSE))
MUTATION_THRESHOLD ?= 85
MUTATION_DIFF_THRESHOLD ?= 90
MUTATION_JOBS ?= $(shell getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 1)
BASE ?= origin/main
MONORI_TOOLS_BIN ?= $(HOME)/.local/bin

WEBBIN := web/node_modules/.bin
PYTHON_SOURCES := $(shell python3 -c 'import tomllib; from pathlib import Path; print(*tomllib.loads(Path("pyproject.toml").read_text())["tool"]["uv"]["workspace"]["members"])')
CLOC_EXCLUDE_DIRS := .git,.worktrees,.claude,node_modules,.venv,__pycache__,.pytest_cache,.mypy_cache,.ruff_cache,dist,static,data,reports,coverage,coverage-baseline,coverage-report,htmlcov,.stryker-tmp,.mutmut-cache,mutants,playwright-report,test-results

.DEFAULT_GOAL := up

.PHONY: prettier ruff ruff-format lint-oxlint lint-eslint lint-sql-general lint-sql-postgres shellcheck shfmt typescript oxlint-types bandit semgrep vitest-unit pytest-unit vitest-components pytest-integration rustfmt clippy cargo-test cargo-replay mfk-parity-check mfk-runtime-check mfk-browser

.PHONY: install setup tools dev down reset-db deploy api web build clean \
        code-stat \
        precommit-install precommit-uninstall \
        fmt fmt-check triple-quotes \
        lint lint-web lint-css lint-html lint-server lint-no-comments lint-sql lint-yaml lint-md lint-docs lint-actions lint-docker lint-shell spell \
        docs-links wiki-check wiki-navigation \
        type type-casts type-front type-back analyze analyze-python-dead-code analyze-javascript-dead-code time-bombs audit audit-deps audit-deps-py audit-secrets \
        test t-workflow t-fast t-medium t-ci t-ci-unit t-slow t-slow-ui t-front t-back t-e2e t-e2e-ui t-visual t-visual-update coverage coverage-baseline coverage-diff perf-front-diff mutation mutation-diff mutation-python m-front m-front-diff m-front-file m-back m-back-diff \
        load load-api load-api-auth load-api-read load-api-write load-api-import load-e2e load-fe load-sqlite load-report \
        schema-diagram check

install: mfk-web
	cd web && npm install --no-audit --no-fund
	cd tools/frontend-perf && npm install --no-audit --no-fund
	uv sync --all-groups
	@if ! command -v cloc >/dev/null 2>&1; then \
		sudo apt-get update && sudo apt-get install -y cloc; \
	fi
	$(MAKE) tools

setup: install

tools:
	MONORI_TOOLS_BIN="$(MONORI_TOOLS_BIN)" bash scripts/install-tools.sh
	uvx --from 'sqlfluff==3.4.2' sqlfluff --version >/dev/null
	uvx yamllint --version >/dev/null
	uvx codespell --version >/dev/null

precommit-install:
	@hook=$$(git rev-parse --git-path hooks)/pre-commit; \
	if [ -e "$$hook" ] && ! grep -q '^# monori-pre-commit-hook$$' "$$hook"; then \
		echo "Refusing to replace an existing non-Monori hook: $$hook"; \
		exit 1; \
	fi; \
	install -m 755 scripts/pre-commit "$$hook"; \
	echo "Installed Monori pre-commit hook at $$hook"

precommit-uninstall:
	@hook=$$(git rev-parse --git-path hooks)/pre-commit; \
	if [ -e "$$hook" ] && grep -q '^# monori-pre-commit-hook$$' "$$hook"; then \
		rm -- "$$hook"; \
		echo "Removed Monori pre-commit hook from $$hook"; \
	else \
		echo "Monori pre-commit hook is not installed"; \
	fi

up:
	$(COMPOSE) -f deploy/docker-compose.dev.yml up --build

down:
	$(COMPOSE) -f deploy/docker-compose.dev.yml down

reset-db:
	rm -f server/data/monori.db server/data/monori.db-wal server/data/monori.db-shm

deploy:
	@rev=$$(git rev-parse HEAD); \
	git fetch -q origin; \
	git merge-base --is-ancestor "$$rev" origin/main || \
		{ echo "revision $$rev is not on origin/main — push it first"; exit 1; }; \
	dispatch_started=$$(date -u +%s); \
	echo "dispatching Deploy for $$rev"; \
	gh workflow run deploy.yaml --ref main -f sha="$$rev"; \
	repo=$$(gh repo view --json nameWithOwner -q .nameWithOwner); \
	run_id=""; \
	for _ in $$(seq 1 30); do \
		run_id=$$(gh run list --workflow deploy.yaml --event workflow_dispatch --limit 20 --json databaseId,headSha,event,createdAt --jq '.[] | select(.headSha == "'"$$rev"'" and .event == "workflow_dispatch" and (.createdAt | fromdateiso8601) >= '"$$dispatch_started"') | .databaseId' | head -n 1); \
		[ -n "$$run_id" ] && break; \
		sleep 1; \
	done; \
	if [ -n "$$run_id" ]; then \
		pending=""; \
		for _ in $$(seq 1 30); do \
			pending=$$(gh api "repos/$$repo/actions/runs/$$run_id/pending_deployments" 2>/dev/null || true); \
			environment_ids=$$(printf '%s' "$$pending" | jq -c '[.[].environment.id] // []' 2>/dev/null || printf '[]'); \
			[ "$$environment_ids" != "[]" ] && break; \
			status=$$(gh run view "$$run_id" --json status -q .status 2>/dev/null || true); \
			case "$$status" in completed|failure|cancelled|skipped|startup_failure|timed_out) break;; esac; \
			sleep 1; \
		done; \
		can_approve=$$(printf '%s' "$$pending" | jq -r 'all(.[]; .current_user_can_approve == true)' 2>/dev/null || printf 'false'); \
		if [ "$$environment_ids" != "[]" ] && [ "$$can_approve" = true ]; then \
			jq -n --argjson environment_ids "$$environment_ids" '{environment_ids: $$environment_ids, state: "approved", comment: "Approved by make deploy"}' | \
				gh api --method POST "repos/$$repo/actions/runs/$$run_id/pending_deployments" --input - >/dev/null 2>&1 || true; \
		fi; \
	fi; \
	echo "follow it with: gh run watch \$$(gh run list --workflow deploy.yaml -L1 --json databaseId -q '.[0].databaseId')"

api:
	uv run --locked --group runtime uvicorn monori.server.app.main:app --port $(API_PORT) --reload

web: mfk-web
	cd web && API_PORT=$(API_PORT) npm run dev

build: mfk-web
	cd web && npm run build
	rm -rf server/static
	cp -r web/dist server/static

clean:
	@root=$$(git rev-parse --show-toplevel); \
	remove_path() { \
		path="$$1"; \
		[ -e "$$path" ] || [ -L "$$path" ] || return 0; \
		resolved=$$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$$path") || return 1; \
		case "$$resolved" in \
			"$$root"/*) rm -rf -- "$$path" ;; \
			*) echo "Skipping path outside repository: $$path" ;; \
		esac; \
	}; \
	for path in \
		.coverage coverage.json server/coverage.xml htmlcov coverage coverage-baseline coverage-report \
		.stryker-tmp reports .mutmut-cache mutants \
		common/build common/monori_common.egg-info \
		ci/build ci/monori_ci.egg-info \
		server/build server/monori_server.egg-info \
		.issue197 server/static ci/coverage.json web/dist web/test-results web/playwright-report; do \
		remove_path "$$path"; \
	done
	find . \
		-path './.git' -prune -o \
		-path './web/node_modules' -prune -o \
		-path './.venv' -prune -o \
		-path './deploy/data' -prune -o \
		-path './.worktrees' -prune -o \
		-path './.claude/worktrees' -prune -o \
		-type d -name '__pycache__' -prune -exec rm -rf {} + -o \
		-type f -name '*.pyc' -delete

code-stat:
	cloc . --exclude-dir=$(CLOC_EXCLUDE_DIRS)

SQLFLUFF := uvx --from 'sqlfluff==3.4.2' sqlfluff

schema-diagram:
	python3 scripts/gen_schema_diagram.py

fmt: schema-diagram fmt-front fmt-back fmt-ci

fmt-front:
	$(WEBBIN)/prettier --write web

fmt-back:
	@(uv run --locked --group format ruff check server --fix >/dev/null 2>&1 || true)
	uv run --locked --group format ruff format server
	$(SQLFLUFF) fix server
	$(SQLFLUFF) fix --dialect postgres server/postgres

fmt-ci:
	@files=$$(git ls-files '*.cjs' '*.css' '*.html' '*.json' '*.jsonc' '*.md' '*.mjs' '*.ts' '*.tsx' '*.yaml' '*.yml' | grep -Ev '^(web|server)/'); [ -z "$$files" ] || $(WEBBIN)/prettier --write $$files
	@(uv run --locked --group format ruff check common ci --fix >/dev/null 2>&1 || true)
	uv run --locked --group format ruff format common ci
	@-$(WEBBIN)/markdownlint-cli2 --fix >/dev/null 2>&1
	@files=$$(git ls-files '*.sh' scripts/pre-commit); [ -z "$$files" ] || shfmt -w $$files

fmt-check: prettier ruff ruff-format lint-sql

prettier:
	@files=$$(git ls-files '*.cjs' '*.css' '*.html' '*.json' '*.jsonc' '*.md' '*.mjs' '*.ts' '*.tsx' '*.yaml' '*.yml'); [ -z "$$files" ] || $(WEBBIN)/prettier --check $$files

ruff:
	uv run --locked --group format ruff check $(PYTHON_SOURCES)

ruff-format:
	uv run --locked --group format ruff format --check $(PYTHON_SOURCES)

triple-quotes:
	uv run --locked python -m monori.ci.lib.triple_quotes --base "$(BASE)"

lint: lint-web lint-css lint-html lint-server lint-sql lint-yaml lint-md lint-docs lint-actions lint-docker lint-shell spell

lint-web: lint-oxlint lint-eslint

lint-oxlint:
	cd web && ./node_modules/.bin/oxlint

lint-eslint:
	cd web && ./node_modules/.bin/eslint "src/**/*.{ts,tsx}" "e2e/**/*.ts" "*.config.ts" stryker.conf.ts

lint-css:
	$(WEBBIN)/stylelint --config web/.stylelintrc.json "web/src/**/*.css"

lint-html:
	$(WEBBIN)/htmlhint web/index.html

lint-server: lint-no-comments ruff

lint-no-comments:
	uv run --locked --group lint python -m monori.ci.lib.no_comments $(PYTHON_SOURCES)

lint-sql: lint-sql-general lint-sql-postgres

lint-sql-general: SHELL := /bin/bash
lint-sql-general: .SHELLFLAGS := -o pipefail -c
lint-sql-general:
	git ls-files --cached --others --exclude-standard -z -- \
		':(icase)*.sql' ':(icase)*.sql.j2' ':(icase)*.dml' ':(icase)*.ddl' | \
		xargs -0 $(SQLFLUFF) lint --

lint-sql-postgres:
	$(SQLFLUFF) lint --dialect postgres server/postgres

lint-yaml:
	uvx yamllint -c .yamllint.yaml .

lint-md:
	$(WEBBIN)/markdownlint-cli2

lint-docs:
	python3 scripts/gen_schema_diagram.py --check

wiki-navigation:
	python3 -m unittest ci.tests.test_wiki

wiki-check: wiki-navigation
	@git ls-files '*.md' | lychee --offline --config .lychee.toml --root-dir "$(CURDIR)" --files-from -

docs-links: wiki-navigation
	@git ls-files '*.md' | lychee --config .lychee.toml --root-dir "$(CURDIR)" --files-from -

lint-actions:
	actionlint -shellcheck=

lint-docker:
	hadolint deploy/Dockerfile.front deploy/Dockerfile.back deploy/Dockerfile.sync deploy/Dockerfile.dev

lint-shell: shellcheck shfmt

shellcheck:
	@files=$$(git ls-files '*.sh' scripts/pre-commit); [ -z "$$files" ] || shellcheck $$files

shfmt:
	@files=$$(git ls-files '*.sh' scripts/pre-commit); [ -z "$$files" ] || shfmt -d $$files

spell:
	uvx codespell --skip='*/mutants/*,server/data/*' web/src $(PYTHON_SOURCES) \
		README.md web/README.md docs Makefile .github

type: type-back type-front

type-casts:
	uv run --locked python -m monori.ci.quality_graph.checks.type_casts --all --output reports/type-casts.json

type-front: typescript oxlint-types lint-eslint

typescript:
# Use TS 7 explicitly; typescript-eslint still requires the TS 5 compiler API.
	cd web && ./node_modules/typescript-compiler/bin/tsc --noEmit

oxlint-types:
	cd web && ./node_modules/.bin/oxlint --type-aware --report-unused-disable-directives --ignore-pattern eslint.config.mjs

type-back:
	uv sync --no-editable --reinstall-package monori-common --reinstall-package monori-ci --reinstall-package monori-server --group type
	UV_NO_SYNC=1 uv run --locked --group type mypy

analyze: bandit semgrep analyze-python-dead-code analyze-javascript-dead-code

bandit:
	uv run --locked --group analyze bandit -q -c pyproject.toml -r $(PYTHON_SOURCES)

semgrep:
	semgrep --error --quiet --config p/python --config p/javascript \
		--exclude-rule python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1 .

analyze-python-dead-code:
	uv run --locked --group analyze vulture

analyze-javascript-dead-code:
	cd web && ./node_modules/.bin/knip --no-progress

audit: audit-deps audit-deps-py audit-secrets

audit-python-env:
	uv sync --locked --group audit

.PHONY: audit-web audit-perf
audit-deps: audit-web audit-perf

audit-web: audit-python-env
	rm -f web/package-lock.json
	cd web && npm install --no-audit --no-fund --silent
	(cd web && npm audit --audit-level=high --json) | \
		uv run --locked --group audit python -m monori.ci.lib.npm_audit_gate

audit-perf: audit-python-env
	rm -f tools/frontend-perf/package-lock.json
	cd tools/frontend-perf && npm install --no-audit --no-fund --silent
	(cd tools/frontend-perf && npm audit --audit-level=high --json) | \
		uv run --locked --group audit python -m monori.ci.lib.npm_audit_gate

# uv resolves the full runtime tree. Audit its pins directly without a second pip/venv.
audit-deps-py: audit-python-env
	@tmp=$$(mktemp -d) || exit 1; \
	trap 'rm -rf "$$tmp"' EXIT; \
	req="$$tmp/requirements.txt"; \
	uv export --locked --group runtime --no-dev --no-emit-workspace --quiet -o "$$req" \
		&& uv run --locked --group audit pip-audit --require-hashes --disable-pip --cache-dir "$$tmp/cache" -r "$$req"

audit-secrets: tools
	@gitleaks_bin="$$(command -v gitleaks || printf '%s/gitleaks' "$(MONORI_TOOLS_BIN)")"; \
	if [ ! -x "$$gitleaks_bin" ]; then \
		echo "gitleaks was not installed at $$gitleaks_bin" >&2; \
		exit 1; \
	fi; \
	"$$gitleaks_bin" detect --no-banner --redact

time-bombs:
	uv run --locked python -m monori.ci.lib.time_bombs --base "$(BASE)"

test: t-front t-back t-e2e

t-workflow:
	env -u GITHUB_STEP_SUMMARY -u MUTATION_SUMMARY_PATH uv run --locked --group test pytest -q ci/tests/test_main_workflow.py ci/tests/test_performance_workflow.py ci/tests/test_public_quality_graph.py

t-fast: vitest-unit pytest-unit t-ci-unit

vitest-unit:
	cd web && npx vitest run --exclude "src/**/*.test.tsx" $(VITEST_ARGS)

pytest-unit:
	env -u GITHUB_STEP_SUMMARY -u MUTATION_SUMMARY_PATH uv run --locked --group test pytest -q server/tests server/fixtures/tests scripts/tests -m "not integration"

t-medium: vitest-components pytest-integration

vitest-components:
	cd web && npx vitest run --exclude "src/**/*.test.ts" $(VITEST_ARGS)

pytest-integration:
	env -u GITHUB_STEP_SUMMARY -u MUTATION_SUMMARY_PATH uv run --locked --group test pytest -q server/tests -m integration

t-ci: t-ci-unit

t-ci-unit:
	env -u GITHUB_STEP_SUMMARY -u MUTATION_SUMMARY_PATH uv run --locked --group test pytest -q ci/tests

t-slow: t-e2e

t-slow-ui: t-e2e-ui

t-front:
	cd web && npx vitest run

t-back:
	env -u GITHUB_STEP_SUMMARY -u MUTATION_SUMMARY_PATH uv run --locked --group test pytest -q server/tests

.PHONY: t-household fixtures-check fixtures-export fixtures-report fixtures-seed

fixtures-seed: mfk-web
	cd web && ./node_modules/.bin/vite build
	bash scripts/pgtests/run.sh --browser --manual
fixtures-report:
	@bash scripts/pgtests/run.sh --report $(REPORT_FLAGS)

fixtures-export:
	@bash scripts/pgtests/run.sh --export-demo

fixtures-check:
	node --test web/e2e/contract/setup.test.ts
	node web/e2e/contract/setup.ts
	uv run --locked --group test pytest -q server/fixtures/tests
	bash scripts/pgtests/run.sh --fixtures-only
	$(MAKE) t-household

t-household: mfk-web
	cd web && ./node_modules/.bin/vite build
	bash scripts/pgtests/run.sh --browser

t-e2e:
	COMPOSE="$(COMPOSE)" bash scripts/e2e.sh

t-visual:
	COMPOSE="$(COMPOSE)" bash scripts/e2e.sh --visual

t-visual-update:
	COMPOSE="$(COMPOSE)" bash scripts/e2e.sh --visual --update-snapshots=changed

t-e2e-ui:
	COMPOSE="$(COMPOSE)" bash scripts/e2e.sh --ui

coverage:
	COMPOSE="$(COMPOSE)" bash scripts/coverage-tree.sh

coverage-baseline:
	uv run --locked --group ci python -m monori.ci.lib.coverage_diff baseline \
		--frontend web/coverage/coverage-summary.json \
		--backend server/coverage.json \
		--output coverage-baseline/baseline.json

coverage-diff:
	@set +e; \
	$(MAKE) coverage; coverage=$$?; \
	rm -rf coverage-report && mkdir -p coverage-report || exit 1; \
	uv run --locked --group test python -m monori.ci.lib.coverage_diff normalize-lcov \
		--input web/coverage/lcov.info --output coverage-report/frontend.lcov; normalize=$$?; \
	uv run --locked --group test diff-cover server/coverage.xml \
		--compare-branch "$(BASE)" --include 'server/app/**' 'common/**' \
		--format json:coverage-report/backend-diff.json --fail-under=100 \
		--total-percent-float --quiet; back=$$?; \
	uv run --locked --group test diff-cover coverage-report/frontend.lcov \
		--compare-branch "$(BASE)" --include 'web/src/**' \
		--format json:coverage-report/frontend-diff.json --fail-under=100 \
		--total-percent-float --quiet; front=$$?; \
	uv run --locked --group test python -m monori.ci.lib.coverage_diff report \
		--frontend web/coverage/coverage-summary.json --backend server/coverage.json \
		--frontend-diff coverage-report/frontend-diff.json \
		--backend-diff coverage-report/backend-diff.json \
		--baseline coverage-baseline/baseline.json --base "$(BASE)" \
		--coverage-exit $$coverage --output coverage-report/report.json; report=$$?; \
	echo "── coverage gates: suite=$$coverage normalize=$$normalize backend=$$back frontend=$$front report=$$report ──"; \
	if [ $$coverage -ne 0 ] || [ $$normalize -ne 0 ] || [ $$back -ne 0 ] || [ $$front -ne 0 ] || [ $$report -ne 0 ]; then exit 1; fi

perf-front-diff:
	BASE="$(BASE)" COMPOSE="$(COMPOSE)" bash scripts/frontend-perf.sh

load:
	@set +e; \
	$(MAKE) load-api; api=$$?; \
	$(MAKE) load-e2e; e2e=$$?; \
	$(MAKE) load-fe; frontend=$$?; \
	exit $$((api || e2e || frontend))

load-api:
	COMPOSE="$(COMPOSE)" bash scripts/load.sh api

load-api-auth:
	COMPOSE="$(COMPOSE)" bash scripts/load.sh auth

load-api-read:
	COMPOSE="$(COMPOSE)" bash scripts/load.sh read

load-api-write:
	COMPOSE="$(COMPOSE)" bash scripts/load.sh write

load-api-import:
	COMPOSE="$(COMPOSE)" bash scripts/load.sh import

load-e2e:
	COMPOSE="$(COMPOSE)" bash scripts/load.sh e2e

load-fe:
	COMPOSE="$(COMPOSE)" bash scripts/load-frontend.sh

load-sqlite:
	@set +e; \
	MONORI_SQLITE_JOURNAL_MODE=DELETE COMPOSE="$(COMPOSE)" bash scripts/load.sh write; delete=$$?; \
	MONORI_SQLITE_JOURNAL_MODE=WAL COMPOSE="$(COMPOSE)" bash scripts/load.sh write; wal=$$?; \
	exit $$((delete || wal))

load-report:
	python3 performance/report.py --input reports/perf --output reports/perf/summary.md

# One sweep at a time, enforced with a worktree-scoped lock rather than a process scan: a
# scan of the process table matches the very recipe shell running it (its arguments carry
# "stryker run"), so it would refuse an empty machine. Stryker mutates web/src in place, so
# two concurrent runs trample each other's files and neither verdict can be trusted.
m-front:
	@set +e; \
	lock=".mutation-front.lock"; \
	mkdir -p "$$lock" 2>/dev/null; \
	trap 'rmdir "$$lock" 2>/dev/null' EXIT; \
	if ! rmdir "$$lock" 2>/dev/null; then \
		holder=$$(cat "$$lock/pid" 2>/dev/null); \
		if [ -n "$$holder" ] && kill -0 "$$holder" 2>/dev/null; then \
			echo "REFUSING to start: a frontend mutation sweep (pid $$holder) already holds $$lock."; \
			echo "Watch it instead of starting a second one: tail -f <its log>."; \
			exit 1; \
		fi; \
		echo "clearing a stale frontend mutation lock (pid $${holder:-?} is gone)"; \
		rm -rf "$$lock"; \
	fi; \
	mkdir "$$lock" || { echo "REFUSING to start: cannot take $$lock"; exit 1; }; \
	echo $$PPID > "$$lock/pid"; \
	thr=$(MUTATION_THRESHOLD); \
	echo "── stryker: building the per-test coverage map; mutation progress begins after this phase ──"; \
	( cd web && MUTATION_THRESHOLD=$$thr ./node_modules/.bin/stryker run stryker.conf.ts ); web=$$?; \
	node scripts/stryker-summary.mjs; \
	echo "── frontend mutation gate (threshold $$thr%): stryker exit=$$web ──"; \
	exit $$web

# mutate a single file for a quick, isolated read: `make m-front-file FILE=src/pages/DashboardPage.tsx`
# a throwaway incremental cache keeps the run fresh and leaves the shared report untouched
m-front-file:
	@if [ -z "$(FILE)" ]; then \
		echo "usage: make m-front-file FILE=src/pages/DashboardPage.tsx"; exit 2; \
	fi
	cd web && ./node_modules/.bin/stryker run stryker.conf.ts --mutate "$(FILE)" --incrementalFile "$$(mktemp -u -t stryker-file.XXXXXX).json"

m-front-diff:
	@set +e; \
	git rev-parse --verify --quiet "$(BASE)" >/dev/null || { echo "mutation-diff: BASE='$(BASE)' is not a valid revision"; exit 1; }; \
	ranges=$$(git diff --diff-filter=ACMR --unified=0 "$(BASE)...HEAD" -- web/src | \
		awk '/^diff --git / { file=$$4; sub(/^b\/web\//, "", file); eligible=(file ~ /^src\/.*\.tsx?$$/ && file !~ /\.test\.tsx?$$/ && file != "src/main.tsx" && file !~ /^src\/test\// && file != "src/components/Meadow.tsx" && file != "src/components/GlyphFlower.tsx" && file !~ /^src\/demo\//); next } \
		/^@@ / { hunk=$$0; sub(/^.*\+/, "", hunk); sub(/ .*/, "", hunk); split(hunk, parts, ","); start=parts[1]; count=(parts[2] == "" ? 1 : parts[2]); if (eligible && count > 0) { end=start + count - 1; found[file] = found[file] (found[file] == "" ? "" : ",") file ":" start "-" end } } \
		END { for (file in found) printf "%s,", found[file] }' | sed 's/,$$//'); \
	if [ -z "$$ranges" ]; then \
		echo "mutation-diff: no changed frontend lines — pass"; exit 0; \
	fi; \
	( cd web && GITHUB_STEP_SUMMARY= MUTATION_THRESHOLD=0 MUTATION_DIFF=1 ./node_modules/.bin/stryker run stryker.conf.ts --incremental --incrementalFile reports/stryker-diff.json --mutate "$$ranges" ); web=$$?; \
	node scripts/mutation-diff-gate.mjs "$(BASE)" web/reports/stryker-diff.json "$(MUTATION_DIFF_THRESHOLD)"; gate=$$?; \
	if [ $$web -ne 0 ] || [ $$gate -ne 0 ]; then exit 1; fi

# Same reason as m-front, and the same worktree-scoped lock rather than a process scan: mutmut
# runs every mutant in one shared /tmp sandbox, so a second sweep on this tree reads and writes
# the first sweep's files and both results are junk.
m-back:
	@set +e; \
	lock=".mutation-back.lock"; \
	mkdir -p "$$lock" 2>/dev/null; \
	trap 'rmdir "$$lock" 2>/dev/null' EXIT; \
	if ! rmdir "$$lock" 2>/dev/null; then \
		holder=$$(cat "$$lock/pid" 2>/dev/null); \
		if [ -n "$$holder" ] && kill -0 "$$holder" 2>/dev/null; then \
			echo "REFUSING to start: a Python mutation sweep (pid $$holder) already holds $$lock."; \
			echo "Watch it instead of starting a second one: tail -f mutmut-stderr.log."; \
			exit 1; \
		fi; \
		echo "clearing a stale Python mutation lock (pid $${holder:-?} is gone)"; \
		rm -rf "$$lock"; \
	fi; \
	mkdir "$$lock" || { echo "REFUSING to start: cannot take $$lock"; exit 1; }; \
	echo $$PPID > "$$lock/pid"; \
	thr=$(MUTATION_THRESHOLD); \
	( mkdir -p mutants && uv run --locked --group mutation scripts/mutmut.sh run --max-children $(MUTATION_JOBS) 2>mutmut-stderr.log ); mutmut=$$?; \
	mv mutmut-stderr.log mutants/mutmut-stderr.log; \
	( mkdir -p mutants && uv run --locked --group mutation scripts/mutmut.sh export-cicd-stats ); export=$$?; \
	if [ $$export -eq 0 ]; then \
		uv run --locked --group mutation python -m monori.ci.lib.mutation_gate mutants/mutmut-cicd-stats.json $$thr; srv=$$?; \
	else \
		srv=$$export; \
	fi; \
	if [ -s mutants/mutmut-stderr.log ]; then echo "── mutmut diagnostics: mutants/mutmut-stderr.log ──"; fi; \
	echo "── Python mutation gate (threshold $$thr%, workers $(MUTATION_JOBS)): mutmut run exit=$$mutmut, mutmut gate exit=$$srv ──"; \
	if [ $$mutmut -ne 0 ] || [ $$srv -ne 0 ]; then exit 1; fi

mutation-python: m-back

m-back-diff:
	@set +e; \
	git rev-parse --verify --quiet "$(BASE)" >/dev/null || { echo "mutation-diff: BASE='$(BASE)' is not a valid revision"; exit 1; }; \
	if git diff --quiet "$(BASE)...HEAD" -- server/app ci/lib ci/quality_graph common; then \
		echo "mutation-diff: no changed Python files — pass"; exit 0; \
	fi; \
	paths=$$(git diff --diff-filter=ACMR --name-only "$(BASE)...HEAD" -- server/app ci/lib ci/quality_graph common | sed -e 's#^server/#monori.server.#' -e 's#^ci/#monori.ci.#' -e 's#^common/#monori.common.#' -e 's#\.py$$##' -e 's#/#.#g' -e 's#$$#.*#' | paste -sd' ' -); \
	if [ -z "$$paths" ]; then \
		echo "mutation-diff: no changed Python source files — pass"; exit 0; \
	fi; \
	set -- $$paths; \
	baseline=$$(mktemp -d); trap 'rm -rf "$$baseline"' EXIT; \
	cold_start=0; if [ -d mutants ]; then cp -a mutants "$$baseline/mutants"; else mkdir -p "$$baseline/mutants"; cold_start=1; fi; \
	( mkdir -p mutants && uv run --locked --group mutation scripts/mutmut.sh run --max-children $(MUTATION_JOBS) "$$@" 2>mutmut-stderr.log ); mutmut=$$?; \
	mv mutmut-stderr.log mutants/mutmut-stderr.log; \
	args="--mutants mutants --baseline $$baseline/mutants --base $(BASE) --threshold $(MUTATION_DIFF_THRESHOLD)"; \
	if [ $$cold_start -eq 1 ]; then args="$$args --skip-new-survivors"; fi; \
	if [ -n "$${MUTATION_SUMMARY_PATH:-}" ]; then args="$$args --summary $$MUTATION_SUMMARY_PATH"; fi; \
	uv run --locked --group mutation python -m monori.ci.lib.mutation_diff_gate $$args; gate=$$?; \
	if [ -s mutants/mutmut-stderr.log ]; then echo "── mutmut diagnostics: mutants/mutmut-stderr.log ──"; fi; \
	echo "── Python diff mutation gate (threshold $(MUTATION_DIFF_THRESHOLD)%, workers $(MUTATION_JOBS)): mutmut run exit=$$mutmut, gate exit=$$gate ──"; \
	if [ $$mutmut -ne 0 ] || [ $$gate -ne 0 ]; then exit 1; fi

mutation-diff:
	@set +e; \
	$(MAKE) BASE="$(BASE)" MUTATION_DIFF_THRESHOLD=$(MUTATION_DIFF_THRESHOLD) m-front-diff; front=$$?; \
	$(MAKE) BASE="$(BASE)" MUTATION_DIFF_THRESHOLD=$(MUTATION_DIFF_THRESHOLD) m-back-diff; back=$$?; \
	echo "── diff mutation gates: frontend exit=$$front, Python exit=$$back ──"; \
	if [ $$front -ne 0 ] || [ $$back -ne 0 ]; then exit 1; fi

mutation:
	@set +e; \
	$(MAKE) MUTATION_THRESHOLD=$(MUTATION_THRESHOLD) m-front; front=$$?; \
	$(MAKE) MUTATION_THRESHOLD=$(MUTATION_THRESHOLD) m-back; back=$$?; \
	echo "── mutation gates: frontend exit=$$front, Python exit=$$back ──"; \
	if [ $$front -ne 0 ] || [ $$back -ne 0 ]; then exit 1; fi

check: fmt-check lint type analyze t-fast

.PHONY: release-acceptance
release-acceptance:
	uv run --group test pytest -q server/tests/unit/test_migration.py server/tests/unit/test_serializers.py server/tests/unit/test_serving.py

MFK_PYTHON ?= python3.15

.PHONY: mfk-test mfk-wasm mfk-wheel mfk-runtime mfk-parity
mfk-test: rustfmt clippy cargo-test cargo-replay

rustfmt:
	cargo fmt --all --check

clippy:
	cargo clippy --locked --workspace --all-targets -- -D warnings

cargo-test:
	cargo test --locked --workspace

cargo-replay:
	cargo run --locked --release -p mfk-cli -- replay mfk/tests/scenarios/refunds.json
	cargo run --locked --release -p mfk-cli -- replay mfk/tests/scenarios/snapshots.json

mfk-wasm:
	cargo build --locked --profile wasm -p mfk-wasm --target wasm32-unknown-unknown
	wasm-bindgen --target web --out-dir target/mfk-web target/wasm32-unknown-unknown/wasm/mfk_wasm.wasm

mfk-wheel:
	rm -f target/mfk-wheels/monori_mfk-*.whl
	uvx maturin@1.16.0 build --out target/mfk-wheels --locked --release -m mfk/bindings/python/Cargo.toml -i "$(MFK_PYTHON)"

mfk-runtime: mfk-test mfk-wasm mfk-wheel
	$(MAKE) mfk-runtime-check

mfk-runtime-check:
	uv venv --clear --python "$(MFK_PYTHON)" target/mfk-env
	uv pip install --no-cache --python target/mfk-env/bin/python --no-index target/mfk-wheels/monori_mfk-*.whl
	node mfk/tests/parity.mjs

mfk-parity: mfk-runtime
	$(MAKE) mfk-browser

mfk-parity-check: mfk-wheel
	cargo build --locked --release -p mfk-cli
	$(MAKE) mfk-runtime-check mfk-browser

mfk-browser:
	node mfk/tests/browser.mjs

.PHONY: mfk-proofs
mfk-proofs:
	@result=$$(z3 mfk/tests/laws.smt2) && printf '%s\n' "$$result" && test "$$result" = "$$(printf 'unsat\n%.0s' 1 2 3 4 5 6)"

.PHONY: mfk-compare
mfk-compare: mfk-wasm
	TZ=UTC node mfk/tests/compare.mjs

.PHONY: mfk-web
mfk-web: mfk-wasm
	mkdir -p web/mfk
	cp target/mfk-web/mfk_wasm* web/mfk/

.PHONY: release-patch release-minor release-major
release-patch release-minor release-major:
	gh workflow run github-release.yml --ref main -f bump=$(@:release-%=%)

.PHONY: coverage-backend-merge coverage-frontend-merge coverage-backend-diff coverage-frontend-diff
coverage-backend-merge:
	uv run --locked --group ci coverage combine coverage-parts/unit.cov coverage-parts/integration.cov
	uv run --locked --group ci coverage json --include='server/app/*,common/*' --fail-under=0 -o server/coverage.json
	uv run --locked --group ci coverage xml --include='server/app/*,common/*' --fail-under=0 -o server/coverage.xml

coverage-frontend-merge:
	test -s web/blobs/unit.json && test -s web/blobs/components.json
	cd web && npx vitest --run --mergeReports=blobs --coverage

coverage-backend-diff: coverage-backend-merge
	uv run --locked --group ci diff-cover server/coverage.xml --compare-branch "$(BASE)" --include 'server/app/**' 'common/**' --fail-under=100 --total-percent-float
	uv run --locked --group ci python -m monori.ci.lib.coverage_diff check-total backend server/coverage.json --base "$(BASE)"

coverage-frontend-diff: coverage-frontend-merge
	uv run --locked --group ci python -m monori.ci.lib.coverage_diff normalize-lcov --input web/coverage/lcov.info --output coverage-report/frontend.lcov
	uv run --locked --group ci diff-cover coverage-report/frontend.lcov --compare-branch "$(BASE)" --include 'web/src/**' --fail-under=100 --total-percent-float
	uv run --locked --group ci python -m monori.ci.lib.coverage_diff check-total frontend web/coverage/coverage-summary.json --base "$(BASE)"

.PHONY: android-test android-check android-debug android-release-dry-run android-smoke
android-test:
	python3 -m unittest discover -s scripts/android
	npm --prefix android/mobile test

android-check: android-test mfk-web
	@echo "621008afc4f5d59357fcf06ffa644dd5aade5e091bdc363742710445f73cdaf8  android/mobile/src-tauri/gen/android/gradle/wrapper/gradle-wrapper.jar" | shasum -a 256 -c -
	npm ci --prefix web
	npm ci --prefix android/mobile
	$(WEBBIN)/prettier --check 'android/mobile/*.{js,jsx,css,html,json}'
	$(WEBBIN)/oxlint -D correctness android/mobile/*.js android/mobile/*.jsx
	cd web && ./node_modules/.bin/vitest run src/demo/seedDemo.test.ts
	cargo fmt --manifest-path android/mobile/src-tauri/Cargo.toml --check
	cd android/mobile && npm run build

android-debug: android-check
	bash scripts/android/build.sh debug

android-release-dry-run: android-check
	bash scripts/android/build.sh

android-smoke: android-check
	bash scripts/android/build.sh smoke

.PHONY: ios-test
ios-test:
	swift test --package-path mobile/ios
