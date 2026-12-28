# Передача задачи #824: от рабочего превью до полного релиза

**Следующему агенту:** доведи [Monori #824](https://github.com/alchemmist/monori/issues/824) до фактической раскатки, проверь результат на GitHub и в кластере, приложи доказательства по каждому пункту и только тогда закрой issue. Не останавливайся на PR, шаблонах Helm, зелёном CI или наличии названий jobs. Пользователь хочет видеть всю цепочку **в одном реальном Release run**, без ручного подтверждения штатного релиза.

Снимок на 28 декабря 2026, 13:15 UTC. Проверялось на `monori@2d250847`, `homelab@101776927`. Оба `main` меняются параллельно. Сначала перечитай актуальные issue (включая комментарии), инструкции обоих репозиториев и состояние сервисов. Старые отчёты и [описание окружений](release-environments.md) местами описывают прошлое состояние.

## Договорённости и границы

- Пользователь просил небольшие проверенные коммиты сразу в `main` и немедленную проверку результата. Соблюдай действующие правила репозитория и обязательные ревью. Не делай force push, не меняй защиту ради обхода. Для параллельной работы используй чистый worktree от `origin/main`, не сбрасывай чужие изменения. Перед push снова fetch/rebase и повторная проверка.
- Владелец **разрешил подключить Prestable к production-БД после проверок безопасности**. Затем явно вывел backup/restore из #824. Не возвращай backup gate, не заявляй о наличии резервных копий. Сохрани защиту от несовместимых миграций, двойного sync, утечки секретов и неправильного кандидата. Разрешение не заменяет доказательство совместимости. Не подделывай attestation.
- **Пользователи Prestable редактируют настоящие данные.** Никакого Playwright, тестовых регистраций, сида и сброса БД в Prestable/Production. Только не меняющий данные smoke. Dev — отдельная постоянная синтетическая БД. PR — собственная БД на номер, сохраняется между push. Не удалять данные ревьюеров. #822 и Golden Dataset ведёт другой агент: интегрируй контракт, не переписывай чужие фикстуры.
- Работа с секретами — только по инструкциям Homelab. Не копируй персональный PAT в кластер, не печатай DSN, ключи, пароли, cookies или токены. Не меняй глобальную DNS-зону, публичный ingress, политику доступа или production в обход обязательных процедур. Если отдельное право недоступно, укажи точный блокер, продолжай независимые проверки.

## Первые 15 минут

На прежнем Mac репозитории в `/Users/antonmoss/code/{monori,homelab}`. Рабочие деревья предыдущего агента `/tmp/monori-824-manifest` и `/tmp/monori-824-observer` могут быть удалены или устареть; не завись от временных скриптов. Из корня Monori:

```sh
git status -sb; git worktree list; git fetch origin main
gh issue view 824 --comments; gh issue view 852 --json body
gh run list -w quality-graph-train.yml -L 5 --json databaseId,status,conclusion,headSha
gh run list -w github-release.yml -L 5 --json databaseId,status,conclusion,headSha
gh run list -w release-watch.yml -L 3; gh run list -w pr-beta.yml -L 5
gh pr list --search 'release-fix- in:head'
gh api repos/alchemmist/monori/actions/variables --jq '.variables[].name'
gh api 'repos/alchemmist/monori/deployments?environment=production&task=monori-rollout&per_page=1' --jq '.[0]|{id,sha}'
kubectl --context Socrat -n argocd get applications.argoproj.io monori monori-dev monori-foundation monori-prestable monori-beta --ignore-not-found
kubectl --context Socrat -n monori-dev get deploy,pods,pvc,ingress
kubectl --context Socrat -n monori-prestable get deploy,pods,networkpolicy
for host in dev prestable; do dig +short "$host.monori.alchemmist.xyz"; done
```

Проверь статусы последнего deployment, фактические GitOps pins, Argo и imageID всех контейнеров. Не считай последний созданный deployment успешным. `bash scripts/release/inventory.sh` — read-only аудит, отчёт с данными ревьюеров не коммитить.

### 1. Разблокировать текущий release train

[PR #863](https://github.com/alchemmist/monori/pull/863) **уже слит** (`7a6cdc63`). Он закрыл прошлый инцидент. [Следующий train 52299409574](https://github.com/alchemmist/monori/actions/runs/52299409574) прошёл admission, но упал: [Hardcoded color](https://github.com/alchemmist/monori/actions/runs/52299409574/job/161742568316), [Web coverage 98.66%](https://github.com/alchemmist/monori/actions/runs/52299409574/job/161747777733), [Python coverage 99.98%](https://github.com/alchemmist/monori/actions/runs/52299409574/job/161748140303) — `server/app/connectors/yandex_pin.py:296` на том SHA. Получи все строки из логов, покрывай поведение тестами, не понижай пороги. Проверь, что уже исправлено другими агентами.

[#852](https://github.com/alchemmist/monori/issues/852) — машинный журнал, на момент снимка `authoring`, run `52299409574`, delivery `5994877`. Найди `release-fix-52299409574`, согласуй с автором/ботом. Доведи до зелёного Quality Graph, разрешённых обсуждений и положенного человеческого merge. Если PR не появляется — смотри `scripts/release/watch.py`, [документацию watchdog](quality-graph-migration.md), Homelab `scripts/n8n/release/README.md` и `openhands/release-bridge`. Не перезаписывай журнал, не отменяй чужие jobs и не фабрикуй успешный статус. После merge убедись, что новый train реально `admitted`, а не `superseded`/`skipped`. Не двигай main бессмысленными push во время admission.

**Критический риск:** при незаданных `MONORI_DEV_GATE` и `MONORI_STAGED` действует старый путь в production. Проверь его до допуска нового кандидата: зелёный train может автоматически выпустить версию без новых стадий. Не включай флаги вслепую. Пока инфраструктура не готова, согласуй с оператором остановку старого пути или введи явно проверяемый fail-closed режим при переходе. Не переключай флаги посреди прогона, не выдавай старый релиз за новый.

## Что реально работает и что доделать

### 2. Превью и общий E2E

- `.github/workflows/pr-beta-build.yml`, `pr-beta.yml`, `pr-beta-retire.yml`, `scripts/release/preview-deployment.cjs`, `scripts/observe-preview.sh`, `scripts/prepare-e2e-browser.sh`, `scripts/run-e2e-shard.sh`, `ci/quality_graph/checks/e2e_target.py`. Доверенный listener из main, источник — текущий same-repo ready head. Артефакты скачивать по ID из конкретного run/attempt. Не исполнять PR-код с секретами. Проверять актуальность головы, публичный HTTPS SHA, три digest, generation и свежий sample до/после браузера. Образ Kosm один на три роли.
- [Оба шарда прошли на #839](https://github.com/alchemmist/monori/actions/runs/52213251737). На #862 три ранее падавших сценария прошли отдельно с реальным publisher artifact и неизменным workload. Не называть это полным зелёным прогоном #862. На #812 миграция конфликтовала с уже существующей `recurring_transactions`; автор уведомлён, БД не сбрасывали. Периодически GitHub ограничивает анонимный reconciler: Homelab `deploy/monori-beta/README.md`, опциональный read-only pulls token. Новые pods ограничены 1 GiB после OOM на #839.
- Пока статус **advisory**, не эквивалент обязательному QG. Доделать интеграцию единого параметризованного E2E-подграфа, изолированное provisioning по #822, одинаковую семантику local/preview/Dev и диагностику без токенов. Проверить `web/e2e/fixtures/household.ts`, `server/fixtures/browser.py`, `web/playwright.household.config.ts`: наличие файла не доказывает удалённого запуска. Два offline bank сценария требуют отдельного сервера. Не раскрывать DB/SSH браузеру.
- Проведи контрольный PR: draft → ready → ошибка → push с сохранённой ручной правкой → старый результат отвергнут → зелёный проверенный head → close/merge и retirement. Доказать fork isolation. После подтверждения паритета синхронно обновить `qg.yaml`, генераторы, required checks, `AGENTS.md`, `.agents/skills/ready-to-merge/SKILL.md`, `docs/development.md` и `web/e2e/README.md`. Устранить цикл «не выйти из draft до ready-only проверки». Не удалять старые гейты до паритета.

### 3. Постоянные окружения — alchemmist/homelab

- Читай `AGENTS.md`, `docs/platform/operational-boundaries.md`, `deploy/monori/stages/README.md`. Argo `monori-foundation` и `monori-dev` были `Synced/Healthy`. Файлы `deploy/argocd/apps/monori-{foundation,dev}.yaml`, `deploy/monori-foundation/`, `deploy/monori/stages/`, `charts/monori/`. Отдельный CNPG `ledger-dev` в `monori-dev-db`, база `monori_dev`, 5 GiB retained, TLS, отдельные роли и PVC. Однократный bootstrap не должен повторно сидить. Не клонировать production. Проверялись соединения Dev → своя БД/sync и запрет общей БД/внешнего egress.
- Dev сейчас **внутренний** (`internalOnly: true`), старый образ `03fd52a5`, схема `0046`. Диагностика через туннель: 60 прошли, 2 упали, 2 offline skipped; повтор demo прошёл с большим таймаутом, typography проверяла изменение из более нового SHA. Это не acceptance. Использовать текущий проверенный кандидат с `/revision.txt`, сверить настоящий публичный вход и все реплики, выполнить полный suite без временных подмен.
- Отсутствовали публичные `dev.monori.alchemmist.xyz` и `prestable.monori.alchemmist.xyz`. Реализовать явный маршрут каждого host, TLS, DNS, идентификацию среды, лимиты signup/ресурсов. Проверить `deploy/public-web/README.md`, `docs/network/public-entry/public-dns.md`, `services/public_entry/`, `deploy/public-web/entrances.yaml`. `shared-candidate` — **живой** production-граф. Одной правки Helm недостаточно. Не запускать глобальный DNS playbook ради двух имён. Проверить все авторитетные ответы, SNI, цепочку сертификата, host routing, стабильность основного входа. Для Dev не оставлять неограниченную публичную регистрацию.
- Prestable пока только namespace с deny-all, без секретов, `deploy/monori/stages/prestable-application.yaml` вне Argo root. Перед подключением обеспечить отдельные runtime credentials, корректную роль БД и TLS, OIDC client/redirect с тем же сопоставлением пользователей и не более слабым входом, cookies/ключи и доступ обычных пользователей. Не копировать production PVC и секреты. Обеспечить изоляцию и корректное чтение зашифрованных полей. UI предупреждает о реальных правках (`StageNotice.tsx`). В `9121ec65` + Homelab `7966ec291` ручные изменения подключений в Prestable запрещены и фоновые задачи отключены. Проверить возможные обходные пути, единственного владельца sync и реальную работу обеих версий, не считать один env-флаг доказательством.

### 4. Общая БД, provenance и активация

- `scripts/release/rehearse-schema.sh <точный production SHA> <путь к Homelab>` запускается из доверенного checkout с `.venv` и локальными инструментами PostgreSQL. На `7a6cdc63` прошла синтетическая репетиция `0046 → 0047` со старым `03fd52a5e1d258944cb9728c2b4ee9f245eda542` и тремя чередующимися записями. Это разные исходники под общим окружением, **не две полноценные сборки**. Повторить с обоими реальными образами и ролями, проверить старый и новый API, фоновые операции, совместимость записей/секретов и sync, отказ при несовместимых изменениях.
- Реализовать недостающую однократную подготовку общей схемы до Prestable с блокировкой, ограничением времени и проверкой старого Production. Проверить текущий `charts/monori/templates/schema-job.yaml`, `files/schema_upgrade.py`, init-контейнер и handoff marker: сейчас Prestable пропускает Job и ожидает уже готовую схему; точное сравнение старого marker может сломать перезапуск. Production не должен повторно мигрировать при продвижении. Никакого ручного исправления marker в обход проверки. При несовместимости блокировать кандидата.
- `192fdbb6`: `scripts/release/compatibility.py` читает проверенный Homelab `deploy/monori/stages/compatibility.json`, привязанный к паре SHA и archive digest. Файл не создавался. Смотри [runbook](release-environments.md). Проверить `MONORI_COMPATIBLE_PAIR`, четырёхчасовой TTL, автоматизировать формирование доказательств после тестов без обязательного ручного действия на каждый обычный релиз. Не заменять результаты константами `true`.
- `github-release.yml`, `release-dev.yml`, `scripts/release/{candidate,observe_stage,soak,deployment,train,publish}.py`, `stage-status.cjs`. Путь: sealed manifest → Dev → два browser shards → accept → Prestable + read-only smoke → 60 мин → та же тройка digest в Production → реальный smoke → GitHub Release. Не пересобирать и не брать более поздний Dev. Проверить, что приложение реально выдаёт наблюдаемые digest. Отдельно проверить production smoke, не полагаться на GitOps push.
- GitHub `dev`/`prestable` main-only были без секретов. Настроить узкие права по реальным `secrets.*` из YAML; проверить `DEV_GITOPS_KEY`, `DEV_ARGO_READ_TOKEN`, `PRESTABLE_GITOPS_KEY`, `PRESTABLE_ARGO_READ_TOKEN`, `ARGOCD_MONORI_TOKEN`, доступ из `production-auto`. Проверить reachability Argo с runner, права `GITHUB_TOKEN` читать Environment policies, правильные `workflow_run.head_sha` и `github.sha`. `MONORI_DEV_GATE=enabled`, затем `MONORI_STAGED=enabled` **только** после рабочих инфраструктуры и контролей. Проверить реальные jobs: не skipped, нет обхода при ошибке/смене флага или отсутствующем артефакте.

### 5. Очередь и операторы

- Создан `production-soak` с таймером 60 минут, main-only, без секретов, admin bypass. Не ослаблять `production` maintenance. Репетиции без rollout: [A отменён](https://github.com/alchemmist/monori/actions/runs/52169474156), [B](https://github.com/alchemmist/monori/actions/runs/52170813727) и [C](https://github.com/alchemmist/monori/actions/runs/52170820275) прошли час последовательно. Это доказывает только тестовый workflow. Проверить shortcut авторизованным оператором, отмену около истечения, veto, запрет rerun и повторной автоматической отправки того же SHA. При функциональном отказе оставить Prestable запущенным. Добавить долговечный veto, если Cancel сам по себе недостаточен.
- В реальном `github-release.yml` всё ещё внешний `monori-release` lock. Разделить владение Dev и downstream по примеру `rehearse-{release,downstream}.yml`: `queue: max` на полном участке Prestable → таймер → Production → подтверждение. Отдельно сериализовать maintenance, rollback/reconcile, финальную публикацию и выдачу версий. B должен завершить Dev пока A ждёт; C не вытесняет B. После A перепроверять актуального предшественника B, не просто сравнивать с устаревшим BASE_SHA. Проверить out-of-order, замену слота, drift, отмену до push, handoff и гонку после push.
- Оператору нужны видимые GitHub Deployments и summary со ссылками на commit, manifest, E2E, среды, время старта/окончания, очередь, skip и stop. Не путать успешный выпуск образов, деплой и тестовый статус. Каждая запись должна указывать на точный SHA кандидата, один writer на окружение.

## Минимальные проверки перед отправкой

```sh
# Monori
make lint-actions
uv run --locked --group quality-graph python scripts/release/render.py
uv run --locked --group test python -m pytest -q ci/tests/test_{preview_candidate,preview_observation,e2e_target,release_handoff}.py
uv run --locked --group test python -m unittest discover -s scripts/release
node --test scripts/release/*test.cjs
# Homelab, из его корня с установленным dev-окружением
python -m pytest -q tests/fast/test_monori*.py
for s in dev prestable; do
  helm template "monori-$s" charts/monori -n "monori-$s" -f "deploy/monori/stages/$s.yaml" >/dev/null
done
```

Дополнить проверками затронутых компонентов, генерацией QG штатными средствами и live-наблюдением после каждого rollout. Не коммитить отчёты с данными пользователей. В #824 обновляй чеклист и прикладывай ссылки на конкретные runs/артефакты, время, SHA, digest и результаты. **Закрывай только после всех acceptance criteria исходной issue**, включая реальный release с полным графом, проверенный contributor flow и публично доступные окружения. Если нет нужного доступа или реального подтверждения — оставь открытой с конкретным следующим действием.
