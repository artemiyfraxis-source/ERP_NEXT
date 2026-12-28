# Разработка: запуск, проверки, переменные окружения

Короткий запуск — в [README.md](../README.md). Здесь подробности, перенесённые из прежнего README 08.12.2026 без
правок, и список переменных окружения. Сервер, обновление, копии — [deploy/README.md](../deploy/README.md).

## Переменные окружения

Все настройки backend читает из переменных `ERP_*`; серверный набор с пояснениями — `deploy/.env.example`.
Описания по модулям лежат рядом с их правилами:

| Переменная | Что задаёт | Где описано |
|---|---|---|
| `ERP_DATABASE_URL` | база приложения (`postgresql+psycopg://…`; локально `sqlite+pysqlite:///preview.db`) | ниже, «База данных» |
| `ERP_SHOP_TZ` | пояс цеха (имя IANA, по умолчанию `Europe/Berlin`): «сегодня», границы дня, показ и печать времени, пояс сессии PostgreSQL; неверное имя — ошибка при старте | `backend/app/shared/clock.py`; ниже, «Время цеха» |
| `ERP_COOKIE_SECURE` | `0` — cookie сессии по HTTP на локальном стенде | [identity-notes](architecture/identity-notes.md) |
| `ERP_GOOGLE_SERVICE_ACCOUNT_JSON` | ключ Google только на чтение (расчёты, импорты) | ниже, «Google» |
| `ERP_WAREHOUSE_RACK_LAYOUT` | раскладка стеллажей склада (JSON) | [warehouse-notes](architecture/warehouse-notes.md) |
| `ERP_PUBLIC_BASE_URL`, `ERP_PASSPORT_SECRET` | QR-ссылки публичных паспортов СИ | [production-notes](architecture/production-notes.md) |
| `VNA_BAND_CORRECTION` | `1` — КБ за переходом, файл которого короче сетки сеанса (TNC, до 11 ГГц), измеряется с поправкой в своей полосе; не включать до подписания изменения СТО ФРАК-002-2026 (пп. 12.5.2, 12.5.3); пусто — как раньше | `backend/app/workflows/vna_band_correction.py` |
| `ERP_LAN_BIND`, `ERP_LAN_NAME`, `ERP_LAN_DNS` | HTTPS сервера прямо в сети цеха: его адрес, имя, роутер; пусто — выключено | [deploy](../deploy/README.md#https-в-сети-цеха) |
| `ERP_QC_BOX_SWEEP` | `0` — воркер не проверяет открытые коробки ОТК (по умолчанию — раз в 5 минут закрывает полные, все изделия которых решены) | `backend/app/workflows/qc_box_sweep.py` |
| `ERP_NEW_USER_PASSWORD` | пароль `app.identity_admin create-user` без вопроса (демо-стенд) | `scripts/demo/run-demo.ps1` |
| `ERP_TEST_POSTGRES_URL` | одноразовая база для PostgreSQL-тестов склада | ниже |
| `ERP_PYTHON` | Python для `npm run check` в CI | ниже |
| `ERP_TEST_WORKERS` | процессов pytest на шард (`auto` — все ядра) и vitest на job; свои исполнители CI | ниже, «Проверка PR» |

## Время цеха

Одно время на всю систему — пояс цеха `ERP_SHOP_TZ`. Код берёт его только из `backend/app/shared/clock.py`: `shop_now`,
`shop_today`, `shop_day`, `shop_midnight`; `datetime.now()` и `date.today()` в `backend/app` запрещает тест. Экран узнаёт пояс
из `GET /api/clock`.

- Длительность — через `as_utc`: разность двух моментов одного пояса идёт по часам на стене и врёт на час в день перевода
  часов. Конец суток — `shop_midnight(день + 1)`, не «+ 24 ч»; граница «не старше» — `shop_ago(now, …)`,
  конец аренды или срока — `shop_ahead(now, …)`, возраст в коде — `elapsed(записано, now)`. `now ± срок` запрещает тест: в ночи
  перевода стрелок он промахивается на час, и задания падают, а аренда кончается раньше выдачи.
- Дата, хранимая моментом (сроки поверки, перенесённые списания), читается через `written_day`.
- Время на выданном документе (ревизия ЭТК, утверждённый комплект ТД, паспорт качества, файл замера СИ) — стенные часы в
  колонке `…_local` без пояса: ставятся один раз при выдаче, печатаются и показываются как записаны. Момент рядом — только
  для порядка и сравнений; новый лист из момента не строится.
- Планируемый старт с экрана несёт пояс (`app/shared/zoned_moment.py`), без него — 422.
- Часы смены хранятся без пояса. Сменился пояс цеха — один раз `python -m app.workflows.shift_zone_move
  --from-zone <пояс>`; в день каждого перевода часов — `--realign --anchor-zone <пояс>` (28.03 и 31.10.2027); отменить последний
  перевод, например до отката версии, — `--revert`. Без `--apply` команда только показывает.
- `npm run test:backend:zones` — тесты времени ещё раз в процессе с поясом UTC и Москвы (в CI — шард 1).

## Проверка PR (CI)

`.github/workflows/check.yml` — 17 job'ов (backend ×10, frontend ×3, сборка, `migrations-pg`, `restore-drill`, итоговый
`check`); имена job'ов читает `scripts/ops/pr-gate.sh`. Где они идут, решает переменная репозитория `CI_RUNNER`:

- не задана (или любое другое значение) — облачные исполнители GitHub;
- `erp-ci` — все job'ы на своих исполнителях (метка `erp-ci`);
- `split` — пополам: на своих backend 3, 4, 7, 8, 9, frontend 1, сборка и `migrations-pg`; на GitHub —
  остальные шарды, `restore-drill` и `check`. Кто где — записано один раз в строках `runs-on` файла `check.yml`.

```bash
gh variable set CI_RUNNER --body erp-ci   # на свои исполнители
gh variable set CI_RUNNER --body split    # пополам
gh variable delete CI_RUNNER              # назад на GitHub — сразу, без PR
```

`gh variable delete CI_RUNNER` — тот же рубильник, если сервер цеха начал отвечать медленнее под проверками.
Ручной запуск на выбранных исполнителях: `gh workflow run check.yml --ref <ветка> -f runner=erp-ci` (или
`-f runner=split`, `-f runner=github`). Если job упал не из-за кода (сеть, исполнитель) — перезапустить только упавшие:
`gh run rerun <id> --failed`.

Полный прогон своей ветки без перевода PR из черновика (тесты идут не на ноутбуке). Ветка должна быть отправлена на
GitHub; проверяется её последний коммит, `gh pr ready` не нужен:

```bash
gh workflow run check.yml --ref <ветка>
gh run list --workflow check.yml --branch <ветка> --event workflow_dispatch -L 1   # номер прогона
gh run watch <id> --exit-status                                                    # в фоне
gh run cancel <id>                                                                 # новый коммит — старый прогон снять
```

Один прогон на готовую работу, не на каждый коммит: ручные прогоны друг друга не отменяют и занимают общих
исполнителей. Два ограничения:

- в ветке должен быть `main` не старше PR #1559 (`c73520b21`) — более старая ветка запустит свой прежний `check.yml`
  на GitHub;
- ручной прогон проверяет только саму ветку, без слияния с `main`, и проверку PR не заменяет:
  `scripts/ops/pr-gate.sh` принимает только прогон самого PR (событие `pull_request`) на его текущем коммите.

Чужой код и свои исполнители — что есть на самом деле:

- `runs-on` для PR из форка выбирает GitHub, но форк запускает СВОЙ файл workflow и может попросить `erp-ci` сам.
- Поэтому обязательное условие — настройка репозитория «одобрять запуски от ВСЕХ внешних авторов»
  (`all_external_contributors`). Проверить: `gh api repos/<owner>/<repo>/actions/permissions/fork-pr-contributor-approval`.
  Пока она стоит, код из форка не запустится без нажатия кнопки одобрения разработчиком.
- Перед каждым job'ом исполнитель сам проверяет событие (`scripts/ci/check-event.py`): только этот репозиторий,
  только `push` / `workflow_dispatch` / `pull_request` из этого же репозитория, только разрешённые авторы (по логину
  и по числовому id). Иначе job падает до первого шага. Это защита от кода из форков и чужих авторов — пока ни один
  job самого репозитория не стал вредоносным.
- Если вредоносным стал хоть один job этого репозитория (например, через пакет npm или pip): он идёт под учёткой
  CI и может отключить проверку для следующих job'ов — своим drop-in'ом systemd в домашнем каталоге (он сильнее
  файла root), через `.env` исполнителя или запустив свой исполнитель с его учётными данными. Тогда остаются только
  ограждение учётки CI на сервере (нет доступа к каталогу и портам прода, к локальной сети и VPN; квоты CPU, памяти
  и диска) и одобрение запусков в GitHub. Локальный прокси исполнителей — не граница: он работает под той же
  учёткой, job может его обойти.
- Закрыть это может только следующий шаг (запланирован, не сделан): одноразовые исполнители (JIT), которые
  запускает управляющий процесс root или другой учётки — с остановкой всех процессов учётки CI и очисткой каталога
  исполнителя между job'ами.

Секретов `check.yml` не использует; `update-server.yml` и `google-access.yml` идут только на облачных.

Подготовка исполнителя: `scripts/ci/install-ci-root.sh` (часть root: дерево инструментов, хук и прокси — только на
чтение для учётки CI; рабочий и временный каталоги ограниченного размера), затем `scripts/ci/prepare-runner.sh` от
учётки CI, затем `scripts/ci/fence-check.sh` — проверка ограждения. Порядок и аргументы — в шапках скриптов.

Изоляция job'ов: PostgreSQL в `services:` публикует 5432 на свободный порт loopback из 20000–29999 (адрес job берёт из
`job.services.postgres.ports`), данные — в tmpfs; каждый PostgreSQL-тест создаёт свою схему; рабочую копию чистит
`actions/checkout`; у каждого исполнителя свои временный каталог, пакеты pip и кеши.

## Тесты на своём ПК с Windows: прогон завис

Тесты стоят на месте, процессор свободен, а в стеке (`-o faulthandler_timeout=120`) — `socket._fallback_socketpair` → `accept`. Это не
тест: `TestClient` на каждый запрос заводит новый цикл событий, а на Windows цикл открывает пару сокетов на 127.0.0.1, и порты закрытой
пары заняты ещё две минуты (`TIME_WAIT`). 44 теста оставляют около 5 тысяч таких сокетов, портов всего 16 384 — двум-трём прогонам сразу
их не хватает. На Linux пара сокетов портов не занимает, в CI этого не бывает.

Прогон с одним циклом событий на процесс (портов не тратит и идёт быстрее):

```powershell
.\.venv\Scripts\python.exe -m pytest -p tests.plugins.one_portal tests/workflows/test_vna_bench_api.py -q -n 4
```

Включается только этим ключом: ни по умолчанию, ни в CI `tests/plugins/one_portal.py` не загружается. Если с ним тест ведёт себя иначе,
чем без него, верно то, что без него, — так гоняет CI.

## Из прежнего README

#### Google: где лежат ключи и как проверить

- Ключ — только в секретах GitHub репозитория (Settings → Secrets and variables → Actions), не в git:
  `ERP_GOOGLE_SERVICE_ACCOUNT_JSON` (JSON-ключ `erp-reader@techmap-498119.iam.gserviceaccount.com`). Деплой на
  сервер передаёт его backend как переменную окружения — так, как это делает `.github/workflows/google-access.yml`.
  ERP им только читает Google: расчёты, импорты, разовый перенос КД.
- Проверка без записи в Google: `python -m app.modules.requests.google_check` (из `backend`) — вход сервисного
  аккаунта, чтение таблиц SUPPLYMAP (`--sheet <ID>` — ещё любая, например расчёт).
  В GitHub она же — Actions → google-access → Run workflow.
- Локальный preview (`.claude/launch.json`) берёт ключ из переменных окружения Windows пользователя (путь к
  файлу ключа), как `$env:` в [requests-notes](architecture/requests-notes.md).

`npm run check` запускает архитектурные Node-тесты (границы модулей; соседняя папка SUPPLYMAP не нужна, CI
гоняет их так же), весь backend через локальный `backend/.venv`, UI-тесты и production-сборку React. Переменная `ERP_PYTHON`
позволяет CI явно указать Python.

Проверки транзакций «Со склада» на PostgreSQL запускаются отдельно, на одноразовой локальной базе
`erp_stock_test` (пользователь должен иметь право создавать схемы):

```powershell
cd backend
$env:ERP_TEST_POSTGRES_URL = 'postgresql+psycopg://erp:erp@localhost:5432/erp_stock_test'
.\.venv\Scripts\python.exe -m pytest tests/procurement/test_stock_cover_postgres.py tests/procurement/test_stock_versions_postgres.py -q
Remove-Item Env:ERP_TEST_POSTGRES_URL
```

Без `ERP_TEST_POSTGRES_URL` эти тесты пропускаются; заданный ошибочный адрес или недоступная БД вызывают
ошибку. Принимаются только loopback-адреса, имя БД `erp_stock_test` и URL без query-параметров;
`ERP_DATABASE_URL` не используется как подключение для тестов; адреса партий проверяются на фиксированной
раскладке склада. Каждый тест создаёт и затем удаляет только свою уникальную схему
`erp_stock_<uuid>`. В CI эта группа обязательна в `migrations-pg` на PostgreSQL 16, отчёт —
`db-snapshots/stock-pg.xml`. Проверяются откаты, конфликты версий и одновременные HTTP-команды покрытия,
привязки и отмены. Это узкая проверка складского резерва на ORM-схеме; Alembic проверяется отдельными
шагами того же job, другие модули и нагрузка здесь не проверяются.

## База данных

```powershell
cd backend
$env:ERP_DATABASE_URL = 'postgresql+psycopg://USER:PASSWORD@HOST:5432/erp_next'
.\.venv\Scripts\alembic.exe upgrade head
cd ..\frontend
npm ci
npm run build
cd ..\backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8021
```

После сборки FastAPI отдаёт React-оболочку по `http://127.0.0.1:8021/`; API
остаётся под `/api`. В режиме разработки UI можно запустить отдельно командой
`npm run dev` в `frontend` — Vite откроется на порту 5176 и проксирует API
на 8021.

Приложение не создаёт таблицы само. Схема меняется только миграциями Alembic (`backend/migrations/`);
цепочку показывает `alembic history`.
