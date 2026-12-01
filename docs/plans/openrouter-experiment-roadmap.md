# LogicMUS OpenRouter experiment roadmap

Дата аудита 2026-12-01 UTC. Статус — документационный план для независимого ревью. Реализация каждого этапа требует отдельного последовательно мержимого PR. Буквы ниже обозначают этапы, номера будущих PR назначит GitHub.

Цель — добавить проверяемый hosted transport, ограниченное исполнение и точный учёт поверх существующего controlled runner, затем подготовить новый научный hosted-протокол. Технологии — Python >=3.13, Pydantic strict models, urllib, SQLite, существующие Z3 и analysis. KISS/YAGNI, без Redis/Celery/Kafka. Исполнитель читает этот план и связанные протоколы, выполняет задачи по одному через executing-plans. Реальные модели, расходы и пилот требуют единого будущего согласования владельцем.

## 1. Проверенная исходная точка

Remote fetch/push — `https://github.com/Volodya1000/LogicMUS-Eval.git`. После `git fetch origin master` локальный HEAD и `origin/master` совпали с `130cc17bad94a881a4bdb91bd470fee4f6659958`. Ветка плана создана непосредственно от этого SHA. Рабочая копия была чистой. На момент аудита GitHub вернул пустые списки открытых issues и более свежих PR. Более свежих commits на master нет. Это снимок на дату аудита, после новых merges потребуется повторная сверка. [База](https://github.com/Volodya1000/LogicMUS-Eval/tree/130cc17bad94a881a4bdb91bd470fee4f6659958).

Корневой AGENTS.md отсутствует. `git ls-files '*AGENTS.md'` пуст, поиск под `/workspace` нашёл AGENTS.md только внутри стороннего установленного LiteLLM в .venv/cache. Эти инструкции не применяются к исходникам проекта. В `/workspace` и `/workspace/.agents` применимых AGENTS.md также не обнаружено. Применены README, pyproject.toml, .pre-commit-config.yaml и тематические документы, перечисленные ниже.

История PR проверена через GitHub, Git log и текущие исходники. SHA в таблице — merge commits, ссылки фиксируют историю изменений.

| PR | Merge SHA | Уже выполненная работа |
| --- | --- | --- |
| [2](https://github.com/Volodya1000/LogicMUS-Eval/pull/2) | d1b2944930f1056a1b69d33269030f3eafebab5c | Точный K MUS, paired presentations, отсутствие CASE_ID-подсказок, grouped leakage gate |
| [3](https://github.com/Volodya1000/LogicMUS-Eval/pull/3) | 7ddff9f9769469d0798ea9176b46d03759269237 | Finalized outcome для каждого случая, знаменатели, versioned metrics, report completion |
| [4](https://github.com/Volodya1000/LogicMUS-Eval/pull/4) | d1e8b81a63ee9b80489c2ef40b7caadc3035a032 | Завершаемый subprocess Z3, trusted solver, subset-minimal MUS и contract errors |
| [5](https://github.com/Volodya1000/LogicMUS-Eval/pull/5) | 2cbd9cab68ba9ba561e567c27df654c6d94ec7eb | Controlled protocol, series, case/family identities и offline preparation |
| [6](https://github.com/Volodya1000/LogicMUS-Eval/pull/6) | 756c7abd86d9128dc813ec0eaa3b7d61a7b74484 | Durable controlled runner, manifest, preflight, journal/replay/resume |
| [7](https://github.com/Volodya1000/LogicMUS-Eval/pull/7) | 71f5e7b1d7528f4e081b825a91a30a4289a184f5 | Offline analysis, typed snapshots, contrasts, atomic publication |
| [8](https://github.com/Volodya1000/LogicMUS-Eval/pull/8) | 348c9d09d0e7b3b9b8699dbe1471cfedcb7b2003 | Confirmation-v1 freeze, readiness/admission и blocked release |
| [9](https://github.com/Volodya1000/LogicMUS-Eval/pull/9) | 8dc9f27d8acbf19194f7eacc7111de432d8cc819 | Controlled-v2 idem counterfactual, smoke через admitted full parent |
| [10](https://github.com/Volodya1000/LogicMUS-Eval/pull/10) | 040052fe392d2823a379513aa934ca72469a9c9d | Проверенные локальные модели и отрицательная template-only диагностика до HTTP |
| [11](https://github.com/Volodya1000/LogicMUS-Eval/pull/11) | e139d67fcfc17b0b8a43262fc91349867fbfdcdb | Offline confirmation-v2-candidate, data audit и явные blocked gates |
| [12](https://github.com/Volodya1000/LogicMUS-Eval/pull/12) | 130cc17bad94a881a4bdb91bd470fee4f6659958 | Native LM Studio input accounting, smoke selection v2, реальные development результаты |

PR #11 имеет повреждённое описательное тело с Windows Unicode traceback. Содержимое проверено по commits `07ffaa1`/`31f0e9b`, FINALIZATION и RESULTS кандидата. PR #12 содержит implementation commit `997da9fe8b405abb6858685abdb7bc34297ed1a9`. Исторические заявления о 549 тестах и Windows hooks относятся к этому PR и его среде, отдельные текущие результаты приведены в разделе 10.

## 2. Архитектура и границы переиспользования

Все пути этого раздела относятся к базовому SHA, полный обзор и пользовательские команды находятся в [README](https://github.com/Volodya1000/LogicMUS-Eval/blob/130cc17bad94a881a4bdb91bd470fee4f6659958/README.md).

| Модуль | Текущее поведение | Минимальная целевая граница |
| --- | --- | --- |
| `cli.py`, `commands/run_experiment.py` | experiment-preflight/initialize/start/resume, отдельные release команды | Сохранить entry points и прежние configs, hosted выбирается явной новой версией/дискриминатором |
| `runner/config.py`, `requests.py`, `preflight.py`, `manifest.py` | Strict Pydantic config, единый production request builder, schema/messages/request hashes, identity и source gate | Добавить backend-specific request options и resume identity, использовать тот же prompt builder |
| `runner/transport.py` | Один urllib POST, redirects/proxies/retries отключены, HTTP envelope и классификация 429/timeout | Явный OpenRouter adapter с тем же one-attempt контрактом и sanitized envelope |
| `runner/inference.py`, `execution.py` | Последовательные jobs, стратегии и finalized reports, processing сохранённого ответа | Ограниченный scheduler вокруг существующей обработки и метрик |
| `runner/journal.py`, `state.py`, `snapshot*.py` | OS writer lock, SQLite DELETE journal, synchronous=EXTRA, identity/head/events, checksum chain, integrity check, replay | Один владелец connection, сериализация durable transitions, versioned events и совместимое чтение |
| `extractor_metadata.py`, `models/evaluation.py`, `evaluation/metrics/` | Usage/finish reason и один outcome на случай, unknown сохраняется | Строгая hosted provenance/cost без изменения scientific eligibility |
| `sandbox/*`, `evaluation/strategies.py` | Подпроцесс, deadline/cleanup, ограниченный namespace, bounded diagnostics, trusted solver и typed Z3ExecutionResult | OS isolation для hosted-generated code с fail-closed launch |
| `analysis/*` | Проверенные snapshots, family grouping, paired contrasts, tables/plots и manifest | Новые provenance/cost поля и compatibility keys, прежняя статистика |
| `confirmation/*`, `smoke_input_selection.py` | Freeze/seal/bind/check/admit и source/runtime/input gates | Новый hosted release и проверяемый candidate handoff |

Текущий worker запускается через `subprocess.Popen` с cwd репозитория и унаследованной средой. Namespace/import restrictions и deadline решают контракт и зависания. В прочитанных launch-модулях отсутствуют OS network namespace, явное удаление окружения, filesystem isolation, CPU/memory/PID quotas. Требования безопасного hosted исполнения этим ещё не доказаны. Описание ограничения есть и в README. Разработка каких-либо обходов сюда не входит. [Launch](https://github.com/Volodya1000/LogicMUS-Eval/blob/130cc17bad94a881a4bdb91bd470fee4f6659958/logicmus_eval/sandbox/executor.py).

## 3. Текущее научное состояние и блокеры

`confirmation-v2-candidate` — offline candidate с receipt, без executable release manifest и admission. Его неизменные data audit/source identities пригодны как вход проверки handoff. CLI пока не имеет candidate-import/handoff verifier. `release-seal-preparation` само по себе не доказывает происхождение перенесённых файлов. Исторический confirmation-v1 содержит известный idem defect. [Candidate FINALIZATION](https://github.com/Volodya1000/LogicMUS-Eval/blob/130cc17bad94a881a4bdb91bd470fee4f6659958/releases/confirmation-v2-candidate/FINALIZATION.md).

Последний локальный development pilot — 10 diagnostic + 66 smoke = **76/96 попыток**, retries 0, confirmation generation 0. По 22 finalized jobs на модель. Qwen и GPT-OSS real_smoke passed, Gemma not_verified после одного Z3 ответа с output 4096/4096. Context gate при этом прошёл. Остаток 18 smoke/20 total попыток не покрывает новый полный run из 22. Изменение caps и повтор требуют будущего проспективного протокола. Новая selection сохраняет исходные восемь UID и добавляет input maxima, после dedup 11 случаев. [Verified-local RESULTS](https://github.com/Volodya1000/LogicMUS-Eval/blob/130cc17bad94a881a4bdb91bd470fee4f6659958/configs/development-smoke-v2/verified-local/RESULTS.md).

Сохранён exact candidate source bundle `9434b557…` и все 130 repository_inputs, новый runtime source `a327cc5f…` архивирован отдельно. Exact intermediate development-parent source `595ec63f…` не восстановлен. Это **provenance gap**. Git содержит компактные receipts, большие raw artifacts остаются локально в ignored bundle. Их наличие и bytes на исходной Windows-машине в этом Cloud-аудите не проверены. GPT-OSS template включает дату 2026-11-28, multi-day clock/template policy не зафиксирована. Native accounting LM Studio ограничен точными installed binaries/templates/configs, для hosted его доказательство заново требуется на уровне доступных hosted данных. `ready_for_scale=blocked` сохраняется до прохождения всех gates. [Метод и ограничения](https://github.com/Volodya1000/LogicMUS-Eval/blob/130cc17bad94a881a4bdb91bd470fee4f6659958/docs/verified-local-development-smoke.md).

## 4. Проверка официальных OpenRouter docs

Проверено чтением публичных docs/API 2026-12-01, без authentication и inference. Web-access использован после HTTP 403 от curl на docs index. Каталог отражает опубликованные сведения, доступ конкретного аккаунта, неизменность weights и принятие exact schema/параметров реальным endpoint ещё не проверены.

- Routing по умолчанию может менять provider. `require_parameters` по умолчанию false, неизвестные параметры могут игнорироваться. Нужны true, один точный model ID и полная endpoint slug, `only` и `allow_fallbacks=false`. Базовая slug может соответствовать нескольким region/variant endpoints. [Provider routing](https://openrouter.ai/docs/guides/routing/provider-selection).
- Structured outputs поддерживаются на уровне endpoint. `strict=true` и локальная Pydantic validation обязательны в будущей hosted версии, provider implementation может различаться. Нужна проверка именно обеих production schemas. [Structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs.md).
- Отсутствующий sampling parameter оставляет upstream default. Фиксировать omission отдельно от explicit value, не заменять unsupported temperature/seed. Reasoning controls зависят от модели/API, перевод `reasoning_effort` в hosted `reasoning` должен быть явным. [Parameters](https://openrouter.ai/docs/api_reference/parameters.md), [Reasoning](https://openrouter.ai/docs/api_reference/responses/reasoning.md).
- Текущие usage docs говорят, что usage возвращается автоматически, старый `usage.include` deprecated. Сохранять prompt/completion/total, reasoning/cache details, cost и cost_details, generation ID. Cost аккаунта и upstream cost имеют разные значения, отсутствие поля остаётся unknown. [Usage accounting](https://openrouter.ai/docs/cookbook/administration/usage-accounting).
- Pricing зависит от endpoint и token class, thresholds/cache. Credit purchase fee указан отдельно от inference, Standard 5.5%, Business 8% на дату проверки. Это ввод для будущего снимка цены, утверждённого бюджета сейчас нет. [Pricing](https://openrouter.ai/pricing).
- Limits различают credit/budget/rate limits. Дополнительные keys не увеличивают capacity. Бесплатные caps и provider 429 требуют отдельной обработки. Сохранить только разрешённые rate-limit/Retry-After headers и error classification. Доступность paid endpoint не гарантирует отсутствие 429. [Limits](https://openrouter.ai/docs/api_reference/limits).
- Batch существует. Один model/provider, окно 24h, retention 30 дней. Результаты сопоставляются по unique custom_id, порядок произвольный. Top-level `provider.only` и `allow_fallbacks` поддерживаются, `order` rejected. Quickstart явно отклоняет остальные sync provider preferences, включая требуемый `require_parameters`. Это конкретный текущий no-go для неизменного контракта A. Routing внутри body не закрепляет provider. Требуется отдельная проверка контракта. [Batch quickstart](https://openrouter.ai/docs/batch-quickstart.md), [Batch overview](https://openrouter.ai/docs/guides/features/batch-api).

Публичные endpoint records получены для всех пяти кандидатов. Полные endpoint slugs, цена, quantization/revision, capability и availability должны быть закреплены перед пилотом. Названия из таблицы не являются допуском.

| Кандидат | Проверенный публичный ID / состояние |
| --- | --- |
| GPT-OSS-20B | `openai/gpt-oss-20b`, endpoint record существует [API](https://openrouter.ai/api/v1/models/openai/gpt-oss-20b/endpoints) |
| GPT-OSS-120B | `openai/gpt-oss-120b`, endpoint record существует [API](https://openrouter.ai/api/v1/models/openai/gpt-oss-120b/endpoints) |
| Qwen3-Coder-30B-A3B | `qwen/qwen3-coder-30b-a3b-instruct`, endpoint record существует, замена сейчас не требуется [API](https://openrouter.ai/api/v1/models/qwen/qwen3-coder-30b-a3b-instruct/endpoints) |
| GPT-6 Luna | `openai/gpt-6-luna`, record содержит несколько endpoints, например `openai`, `openai/flex`, `google-vertex/global`; variant/tier выбирать явно [API](https://openrouter.ai/api/v1/models/openai/gpt-6-luna/endpoints) |
| Claude Haiku 5.5 | `anthropic/claude-haiku-5.5`, endpoint record существует [API](https://openrouter.ai/api/v1/models/anthropic/claude-haiku-5.5/endpoints) |

## 5. Последовательность PR и общие требования

Порядок merge — A, S при необходимости, B, C, D с go/no-go, E. S обязателен до любого hosted Z3 исполнения, если требуемая изоляция ещё отсутствует. A–D проходят offline/fake проверки, запуск пилота остаётся будущим отдельно согласуемым действием. D может завершиться документированным no-go, E от него не зависит при выборе sync режима.

Все новые конфигурации и persisted events имеют явную версию. Strict Pydantic, extra=forbid, конечные числа и типизированные discriminated results. Нормализованный JSON допускается только на внешней границе с немедленной валидацией. Не расширять Any внутри нового core. Старые configs/events/reports должны читаться по прежним правилам, неизвестные новые версии отклоняются до HTTP. Новые параметры входят в identity, source/runtime/config drift блокирует resume. Сохранить freeze, SMT, leakage, context, HTTP origin и admission checks.

Для каждого PR сначала добавить точные regression fixtures в указанные тесты, подтвердить отказ до изменения, затем минимальную реализацию, проверки entry point и commit. Перед merge независимое ревью. Подробные интерфейсы ниже — целевые решения плана, существование новых типов не заявляется.

### A. OpenRouter transport и provenance

Файлы — расширить `runner/config.py`, `requests.py`, `transport.py`, `inference.py`, `manifest.py`, `extractor_metadata.py`, `models/evaluation.py`, `analysis/models.py`. Новый небольшой `runner/openrouter.py` допустим для capability validation и response normalization. Tests — `test_runner_transport.py`, `test_controlled_runner.py`, `test_cli.py`, `test_analysis_outcomes.py`.

- [ ] Ввести backend discriminator, hosted profile с exact model/canonical revision, exact endpoint slug и snapshot hash capabilities. Старый local config roundtrip и request bytes должны пройти golden regression.
- [ ] Построить один non-streaming Chat Completions request через существующие prompts/schemas. Явно закрепить `provider.only=[exact_slug]`, `allow_fallbacks=false`, `require_parameters=true`, strict JSON schema, reasoning и sampling. Запретить model fallback arrays, routers/latest/динамические варианты, plugins, message transforms и response healing в hosted scientific режиме.
- [ ] Проверить endpoint capabilities для каждого заданного поля. Если параметр неподдержан или точность endpoint selection недоказуема, отказ до отправки. Нельзя удалить параметр ради успешного HTTP. Не требовать temperature от модели, которая её не поддерживает, её omission заранее фиксируется в протоколе.
- [ ] Определить `HostedAttemptResult` как tagged success/http_error/transport_unknown с typed usage/provenance. Сохранять точные отправленные body bytes/digest, schema/messages, sanitized URL, adapter/version, requested и observed model/provider, generation/request IDs, timestamps, finish_reason/native_finish_reason, usage/cost. Exact provenance означает exact доступные наблюдения, upstream weights/template и принятые settings без evidence остаются unknown.
- [ ] Redaction до persistence для response/error envelopes. Allowlist headers, отсутствие auth/cookies/key/env и credentials в URL. Сохранённое тело провайдера проверять на случайное отражение фиктивного key. Пара raw/normalized формируется из одного sanitized envelope с hashes, отдельно declared и observed values.
- [ ] CLI fake HTTP test через experiment entry points проверяет actual serialized body, schema rejection, refusal, length, empty/malformed response, provider/model mismatch, missing usage, zero vs null cost, 429, timeout, 5xx, redirect denial и отсутствие скрытых retries. Identity drift отвергается до HTTP, завершённый resume даёт ноль POST, persisted response обрабатывается без нового POST.

Критерий merge — локальная совместимость, strict typed normalization и replay parity проходят. Реальная работоспособность OpenRouter остаётся непроверенной до утверждённого пилота. Альтернатива SDK/LiteLLM требует доказательства отсутствия rewriting/retries и exact provenance, поэтому минимальное решение использует текущий urllib boundary.

### S. Минимальная безопасная граница Z3

Файлы — `sandbox/executor.py`, `process_lifecycle.py`, `protocol.py`, `models/evaluation.py`, при необходимости небольшой platform launcher. Tests — `test_isolated_sandbox.py`, `test_sandbox.py`, `test_trusted_solver.py`, CLI integration. Зависит от анализа текущего worker, merge до hosted Z3.

- [ ] Зафиксировать Linux runner contract с network disabled, пустым environment без секретов, read-only минимальным runtime, отдельным пустым workspace/tmp, без repo/home/host mounts, непривилегированным UID, drop capabilities и no-new-privileges. Установить конечные CPU, memory, PID, output и wall-time limits, завершение всей группы и уборку потомков.
- [ ] Launcher возвращает строго типизированные success/contract_error/resource_limit/isolation_unavailable/worker_error. При отсутствии любого required isolation property запуск fail closed до generated code. Python namespace не служит доказательством OS isolation.
- [ ] Безвредные проверки свойств используют фиктивный env marker, временный sentinel file вне sandbox, loopback fixture с синтетическим ответом и benign bounded workload. Проверять недоступность marker/file/network, limits и cleanup через test harness/runtime metadata. Не создавать exploit payloads, обходы или vulnerability scanners.
- [ ] Проверить trusted SAT/UNSAT, exact rule IDs, subset-minimal MUS, malformed output, startup failure, cancellation, cleanup и replay существующих benign programs. Исторический режим читается с прежним protocol ID.

Альтернатива — ограниченный декларативный JSON AST Boolean/Int/Real formulas с allowlist operators, типами и размерами вместо произвольного Python. Допустима только отдельной versioned strategy после доказательства semantic/scientific parity на полном поддержанном DSL, включая numeric expressions и failures. Изменение задачи трансляции требует отдельного контраста и не переносит результаты старой стратегии автоматически. Выбор container/namespace launcher определяется доказуемыми свойствами и доступным runtime, установка внешней инфраструктуры в текущий PR не входит.

### B. Ограниченная очередь и single SQLite writer

Файлы — `runner/execution.py`, `inference.py`, `journal.py`, `state.py`, `snapshot_models.py`, `config.py`, новый `runner/scheduler.py`. Tests — `test_run_journal.py`, `test_controlled_runner.py`, offline scheduler fixtures. Зависит от A и S для Z3.

- [ ] Добавить положительные finite global/per-backend in-flight limits, bounded queue, fair dispatch и backpressure. Default concurrency=1. Один coordinator владеет SQLite connection/OS lock, workers передают typed completion events. HTTP и Z3 slots лимитируются отдельно, чтобы ответы не создавали неограниченную очередь processing.
- [ ] Durable attempt intent фиксируется до сетевого действия, durable response/error до processing, finalized outcome ровно один на job. Unique attempt/job IDs и deterministic projections сохраняют scientific accounting при unordered completion.
- [ ] 429 handling учитывает sanitized Retry-After, capped backoff/jitter, total deadline и attempt limits. После явного retryable rejection политика retry ограничена, timeout/disconnect после возможной отправки дают indeterminate. Скрытая библиотечная повторная отправка запрещена.
- [ ] Graceful shutdown прекращает dispatch, сохраняет полученные результаты, ждёт ограниченное время и завершает workers. Crash после intent/HTTP/response/finalize тестируется раздельно. Indeterminate по умолчанию halt, автоматическая пересылка запрещена. Exactly-once HTTP не гарантируется, durable локальные IDs не доказывают remote deduplication.
- [ ] Fake HTTP + temp SQLite тестируют global/backend maxima, queue bound, duplicate completion, writer contention, crash/reopen, partial processing, cancellation, report consistency и completed no-op resume. Corrupted/missing journal, chain/head mismatch и несовместимая identity отклоняются.
- [ ] Offline benchmark на фиксированных synthetic latency/errors сравнивает concurrency=1 и несколько bounded значений, throughput, peak queue/RSS и SQLite time. Replay тех же responses должен дать идентичные normalized scientific outcomes/denominators/tables/contrasts, исключая порядок событий и timing. Скорость реального API из mock benchmark не выводится.

Критерий merge — bounded resources, сохранение всех attempts и exactly-one finalized scientific outcome, recovery и parity. WAL или несколько writers сейчас не требуются. SQLite остаётся на локальной устойчивой FS.

### C. Атомарные лимиты количества и денег

Файлы — `runner/journal.py`, `state.py`, `config.py`, `scheduler.py`, новые небольшие `runner/budget.py` и typed price models, accounting/report consumers. Использовать существующий подход резервирования smoke как исторический reference, текущий serial runner не имеет общей money-ledger реализации. Tests — budget races с temp SQLite, journal recovery и CLI.

- [ ] Ввести immutable PriceSnapshot для model/canonical/provider endpoint/tier/currency/unit, prompt/output/cache/reasoning classes, thresholds, timestamp и source hash. Decimal из строк или целые денежные единицы с явным scale, никакого float для сумм. Отрицательные/NaN/неизвестные цены отклоняются до dispatch.
- [ ] До каждого HTTP attempt одна SQLite transaction проверяет run/global/backend count caps и monetary spent+reserved+unknown exposure, затем резервирует count и консервативный upper bound cost. Если budgets shared несколькими runs, использовать общий local ledger и атомарные уникальные reservation IDs. Нельзя резервировать отдельно от check.
- [ ] Для reservation доказать верхнюю оценку input плюс полный output/reasoning cap и цены cache/threshold. Hosted schema/tokenizer overhead unknown требует доказуемой консервативной оценки или fail closed. Reasoning входит в billed completion там, где таков контракт, не добавлять его второй раз. Cache discount не считать гарантированным.
- [ ] Settlement по authoritative usage.cost сохраняет reported charge отдельно от оценочного token calculation и fee. Unknown cost/ambiguous send удерживает exposure до reconciliation, crash не освобождает резерв автоматически. Repeated import/settlement идемпотентны, terminal errors не означают нулевой charge без evidence.
- [ ] Изменение цены/endpoint/currency или discrepancy сверх зафиксированного правила останавливает новые dispatch fail closed. Для уже in-flight сохранить обязательства. Snapshot freshness и revalidation cadence фиксируются до run, local estimate не объявлять гарантией remote bill.
- [ ] Report показывает planned/attempted/finalized, settled spend, reservations, unknown/indeterminate exposure, retries и цену/endpoint, reconciliation adjustments с provenance. Count retries входит в budgets.
- [ ] Barrier tests конкурируют за последнюю count slot/денежную единицу, проверяют rollback, crash до/после reserve/send/settle, duplicate settlement, unknown usage, price change, tier/cache/reasoning arithmetic и отсутствие oversubscription. Fake CLI run доказывает остановку до HTTP при exhaustion.

До реального пилота владелец задаёт внешний per-key cap/доступные модели и account spending protection. Это отдельная защита, настройка ключа сейчас не разрешена. Неизвестные особенности enforcement/billing latency должны попасть в будущий approval packet. Невозможность строгого upper bound блокирует обещание абсолютного локального денежного потолка.

### D. Batch с доказанным go/no-go

Файлы — prospective capability decision в docs, при go новые `runner/batch.py`/typed batch models плюс journal/import integration и CLI commands. Зависит от A/B/C, результатов secure isolation для импортируемого Z3 и проверенного sync baseline.

- [ ] Составить per-model/provider matrix exact schema, routing, all sampling/reasoning fields, usage/finish_reason/cost, native IDs, result format и scientific comparability. Batch guide подтверждает только часть routing, **текущий результат допуска — no-go до доказательства всех полей**, включая require_parameters-equivalent enforcement и exact endpoint pin. Документация прямо отвергает other sync preferences, поэтому прямой перенос A несовместим. Пересмотр возможен только при официальном эквивалентном механизме enforcement с проверяемым capability contract. Никакого автоматического fallback в sync или другой provider.
- [ ] При недостаточном контракте мержить минимальный no-go документ с конкретным неподтверждённым полем и условием пересмотра. При go закрепить top-level provider, immutable ordered request artifact и custom_id mapping к run/job/attempt/request hash. Параметры вне requests сериализовать до requests по требованию API.
- [ ] До submit persist reservation и submission intent с digest всего payload. После timeout без batch ID status=indeterminate_submit, reconciliation по доступным remote records вручную проверяемым способом. Само наличие custom_id не гарантирует idempotency create, blind resubmit запрещён.
- [ ] Durable batch ID/status/poll/import journal. Терминальные partial/expired/cancelled результаты импортировать по custom_id, проверять membership, response hash и schema. Identical duplicates дают no-op, conflicting duplicates блокируют import. Отсутствующие результаты остаются missing/unknown, unordered results не меняют пары.
- [ ] Скачать durable inputs/results/status/usage до retention expiry. Poll без generation, bounded timeout/backoff, local import crash/resume и cursor replay идемпотентны. При no-go sync остаётся заранее выбранным режимом нового протокола.
- [ ] Fake tests покрывают unknown submit, status transitions, partial unordered pages, duplicate/missing/foreign IDs, failed items, expiry, price changes и повторный import. Parity сравнивает одни и те же saved responses через sync и batch normalization/analysis. Реальная distributional comparability требует будущей заранее определённой development проверки и допуска.

### E. Новый versioned hosted scientific release

Файлы — новый каталог `releases/hosted-<version>/`, новый protocol/RunConfigs/AnalysisPlan, `confirmation/*` handoff verifier только при доказанной необходимости. Существующие candidate/release/results сохраняют identities и bytes. Tests — `test_confirmation_candidate.py`, `test_confirmation_release.py`, `test_controlled_analysis.py`, `test_infrastructure_evidence.py`.

- [ ] Зафиксировать научный дизайн до confirmation. 19 ячеек × 256 SAT/UNSAT пар = 4864 пары = **9728 примеров**, **2816 distinct family_id** из-за повторного использования семейства в нескольких ячейках. Две стратегии дают **19 456 jobs на модель**, пять моделей **97 280 до retries**. Family/cell occurrences 4864 нельзя выдавать за независимые семьи. Основная сетка и seeds берутся из candidate protocol, изменения требуют новой версии и объяснения.
- [ ] Пререгистрировать гипотезы noise_sweep, K sweep в пределах топологии, topology panel как описательные сопоставления, direct/Z3 paired contrasts и сравнения моделей. Полные model/provider/revision/tier/reasoning/sampling/schema/clock условия определяют treatment. Текущий AnalysisPlan поддерживает только contrast kind strategy/noise. Для model comparisons потребуется минимальное versioned расширение analysis/plan.py и contrasts.py с проверкой совпадающих case_uid и family clustering. K sweep остаётся непарным, topology panel меняет topology и K совместно. Сравнение моделей не устанавливает причинный эффект числа параметров, dense/MoE, активных/полных параметров или tokenizer.
- [ ] AnalysisPlan заранее фиксирует inclusion, failures/refusals/truncation в знаменателях, SAT accuracy, macro metrics, MUS Exact Match по всем gold UNSAT и validity/minimality diagnostics. Paired keys case_uid, cluster family_id, CI/bootstrap seed/repetitions, pointwise/multiplicity policy и неполные пары проверяются существующим analysis. Не объединять development и confirmation. Confirmation не используется для tuning caps, retries, prompts, selections или model choice.
- [ ] Development отдельно проверяет обе exact schemas, достаточность reasoning/output budgets, max input coverage, context, duration, transport provenance, unknown usage и no-op resume. Hosted upstream exact tokenizer/template могут быть недоступны, явно определить admissibility с наблюдаемыми counts и консервативными bounds. Не выдавать local native method за hosted proof. На каждую модель независимый capability/admission статус.
- [ ] Candidate handoff проверяет exact data bytes, receipt, raw index, origin one-attempt chain, source/environment, reference SMT/MUS, leakage и plan identities. Тесты rejecting byte/source/receipt drift и incomplete provenance. Не переписывать checksum fields и не повторять generation ради лучшего leakage. Неподтверждённое происхождение получает явно ограниченный статус, blocked не становится ready.
- [ ] Freeze нового release до HTTP, preparation seal, backend/smoke checks, AnalysisPlan UUID binding, release-check/admission по существующим gates. Проверить целевой путь обычными release CLI entry points на mock fixture. Выпуск реального release и запуск выполняются после будущего согласования.

## 6. Исполнение, durable artifacts и передача

Codex Cloud используется для разработки и offline CI. Длительный real run планируется на Linux VPS либо собственном сервере. Покупка, provisioning, ключи и внешние настройки сейчас не входят в разрешённый объём. Перед выбором машины проверить OS isolation support, CPU/RAM/PID/storage bounds и локальную FS semantics. Минимальное исполнение — один Python coordinator со SQLite, bounded workers и supervisor shutdown policy.

Durable run directory содержит immutable protocol/config/request/price/capability/source/runtime snapshots, prepared data/receipts, identity, SQLite journal и budget ledger, sanitized responses, projections, logs и analysis manifest. Артефакты индексируются SHA256. Для backup использовать согласованный SQLite backup/checkpoint под coordinator control, не копировать живой DB как отдельный файл без проверки. Проверить restore на пустой машине offline, checksums, replay и completed no-op resume с нулём network generation. Исходные source archives переносить вместе с происхождением, CRLF/LF различия фиксировать как bytes.

Диагностика показывает queue/in-flight, writer lag, 429/backoff, attempts, unknown exposure, truncation/context/schema/Z3 errors, disk free и последний durable event. Logs не содержат credentials. Backups и remote upload выбираются владельцем позже, retention OpenRouter не заменяет собственный архив. Наличие исходных ignored artifacts и закрытие parent provenance gap сейчас не подтверждены.

## 7. Угрозы, риски и проверяемые реакции

| Условие | Требуемая реакция и владелец проверки |
| --- | --- |
| Provider меняется, unsupported parameter исчезает | A отклоняет capability mismatch до HTTP, drift блокирует resume |
| Ответ отражает key или содержит неожиданный metadata | A redaction/allowlist с fake credentials до persistence |
| Generated program получает host network/env/files или runaway resources | S fail closed, benign property tests, bounded cleanup |
| Crash между intent и response, неизвестное списание | B/C/D indeterminate, удержание exposure, отсутствие blind resend |
| Duplicate/out-of-order completion, потеря пары | B/D unique events и E membership checks, parity analysis |
| Budget race, price drift, reasoning double count | C atomic reservation/settlement, exact arithmetic и stop dispatch |
| Hosted revision/template скрыты или меняются | E unknown provenance и ограничение выводов, новая версия/допуск |
| Непереносимые локальные archives или provenance gap | E explicit handoff rejection, immutable evidence и blocked статус |
| Cloud/VPS disk loss, несогласованный backup | Проверенный restore и durable journal, потеря данных остаётся риском до теста |

## 8. Чек-лист готовности

- [ ] A merged, exact request/provenance/local/resume regressions прошли.
- [ ] S merged либо существующая эквивалентная isolation доказана, fail-closed проверен на execution host.
- [ ] B merged, bounded concurrency/crash recovery/offline benchmark и scientific replay parity прошли.
- [ ] C merged, цены/лимиты/unknown policy и budget races проверены.
- [ ] D имеет явный per-model go либо точный no-go, режим E зафиксирован без fallback.
- [ ] E имеет новый protocol и проверенный data handoff, все обязательные admission gates passed.
- [ ] Raw archives, source/runtime, backup/restore и diagnostic workflow доступны на целевой машине.
- [ ] Владелец одним будущим решением утвердил exact models/endpoints, версии, caps/retries, count/money budgets, внешнюю защиту ключа, машину и ограниченный real development pilot. После его результатов отдельный release readiness check определяет допустимость confirmation.

## 9. Неподтверждённое

В этом этапе не проверены платные HTTP, account/key permissions, реальная поддержка exact production schemas и reasoning/sampling у каждого endpoint, effective hosted defaults/weights/templates, фактический bill, Batch parity, требуемая OS isolation, raw Windows archives и восстановление parent source. Для них определены gates выше. Изменение документа не закрывает эти пункты.

## 10. Проверки документационного PR

Текущие команды выполняются на базовых исходниках плюс один Markdown файл. Проверяется пользовательский entry point `python -m logicmus_eval.cli --help`, существующие CLI integration tests входят в pytest. Реальные experiment-start/resume с моделями не выполняются. Проверки выполнены в имеющемся `.venv`, без изменения lockfile и исходников. `python -m logicmus_eval.cli --help` завершился с кодом 0. `.venv/bin/pytest -q` дал 548 passed / 1 failed за 71.17s. Failure `test_mypy_checks_analysis_attributes_and_interval_fields` воспроизводит пять baseline platform typing errors ниже. `.venv/bin/ruff check .` прошёл, `.venv/bin/ruff format --check .` подтвердил 213 formatted files. `.venv/bin/mypy` нашёл 5 errors в 2 файлах из 139 проверенных — Windows `subprocess.CREATE_NO_WINDOW`, `msvcrt.locking`, `msvcrt.LK_NBLCK` и два unused POSIX type ignores в `runner/journal.py`. Pylint выявил `E0401 Unable to import msvcrt` в том же journal. Это существующие Linux portability blockers базовых исходников, требуется отдельное исправление, чтобы получить зелёные Linux checks. Документационный PR исходники не меняет.

GitHub `gh run list --branch master --limit 5` вернул пустой список, `.github/workflows` отсутствует. Подтверждённого текущего CI run для SHA `130cc17bad94a881a4bdb91bd470fee4f6659958` нет. Локальные результаты не называются GitHub CI.

Дополнительные ограничения Batch на дату проверки — отмена активного batch не поддерживается, ZDR и regional residency недоступны, body limit 200 MB, прочие upstream/account limits динамичны. Ошибки 413/429 требуют ограниченного разделения/ожидания по будущему протоколу, completed может содержать failed items. Скидка обычно около 50% не заменяет exact endpoint price snapshot. [Batch limitations](https://openrouter.ai/docs/guides/features/batch-api).

`PRE_COMMIT_HOME=/tmp/logicmus-pre-commit UV_CACHE_DIR=/workspace/.logicmus-uv/cache UV_NO_SYNC=1 UV_OFFLINE=1 .venv/bin/pre-commit run --files docs/plans/openrouter-experiment-roadmap.md` выполнен. Применимые whitespace/EOF/large-file/merge-conflict/private-key/format hooks прошли, Python/TOML/YAML/lock hooks пропущены по штатным file filters. Always-run pytest повторил baseline failure — 548 passed / 1 failed за 66.56s. Полный pre-commit поэтому failed. Первый запуск pre-commit упёрся в read-only home cache, повтор с writable /tmp cache завершился. Pylint также повторён с writable PYLINTHOME, сохранился только описанный E0401. Проверки не отключались и критерии не ослаблялись. `git diff --cached --check`, проверка состава A/S/B/C/D/E, арифметики и существования repository link targets прошли.
