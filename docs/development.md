# Разработка: запуск, проверки, переменные окружения

Короткий запуск — в [README.md](../README.md). Здесь подробности, перенесённые из прежнего README 08.12.2026 без
правок, и список переменных окружения. Сервер, обновление, копии — [deploy/README.md](../deploy/README.md).

## Переменные окружения

Все настройки backend читает из переменных `ERP_*`; серверный набор с пояснениями — `deploy/.env.example`.
Описания по модулям лежат рядом с их правилами:

| Переменная | Что задаёт | Где описано |
|---|---|---|
| `ERP_DATABASE_URL` | база приложения (`postgresql+psycopg://…`; локально `sqlite+pysqlite:///preview.db`) | ниже, «База данных» |
| `ERP_COOKIE_SECURE` | `0` — cookie сессии по HTTP на локальном стенде | [identity-notes](architecture/identity-notes.md) |
| `ERP_GOOGLE_SERVICE_ACCOUNT_JSON` | ключ Google только на чтение (расчёты, импорты) | ниже, «Google» |
| `ERP_WAREHOUSE_RACK_LAYOUT` | раскладка стеллажей склада (JSON) | [warehouse-notes](architecture/warehouse-notes.md) |
| `ERP_PUBLIC_BASE_URL`, `ERP_PASSPORT_SECRET` | QR-ссылки публичных паспортов СИ | [production-notes](architecture/production-notes.md) |
| `ERP_NEW_USER_PASSWORD` | пароль `app.identity_admin create-user` без вопроса (демо-стенд) | `scripts/demo/run-demo.ps1` |
| `ERP_TEST_POSTGRES_URL` | одноразовая база для PostgreSQL-тестов склада | ниже |
| `ERP_PYTHON` | Python для `npm run check` в CI | ниже |
| `ERP_TEST_WORKERS` | процессов pytest на шард (`auto` — все ядра) и vitest на job; свои исполнители CI | ниже, «Проверка PR» |

## Проверка PR (CI)

`.github/workflows/check.yml` — 17 job'ов (backend ×10, frontend ×3, сборка, `migrations-pg`, `restore-drill`, итоговый
`check`); имена job'ов читает `scripts/ops/pr-gate.sh`. Где они идут, решает переменная репозитория `CI_RUNNER`:

- не задана — облачные исполнители GitHub (`ubuntu-latest`, `restore-drill` — `ubuntu-24.04`), как раньше;
- `erp-ci` — свои исполнители (метка `erp-ci`) в отдельной учётной записи без sudo и без доступа к цеху и
  production: Linux, rootless Docker для контейнеров PostgreSQL.

```bash
gh variable set CI_RUNNER --body erp-ci   # на свои исполнители
gh variable delete CI_RUNNER              # назад на GitHub — сразу, без PR
```

`gh variable delete CI_RUNNER` — тот же рубильник, если сервер цеха начал отвечать медленнее под проверками.
Ручной запуск на выбранных исполнителях: `gh workflow run check.yml --ref <ветка> -f runner=erp-ci` (или
`-f runner=github`).

PR из чужого форка всегда идёт на облачные исполнители, что бы ни стояло в переменной; секретов `check.yml` не
использует. `update-server.yml` (выкладка на сервер) и `google-access.yml` (ключ Google) остаются только на облачных.

Подготовка исполнителя (новый или пересобранный): `scripts/ci/prepare-runner.sh` — идемпотентно, без root. Ставит
Python 3.12 и Node 22 туда, где их ищут `setup-python`/`setup-node` (своей сборки Python под эту версию Ubuntu у
GitHub нет), shellcheck и клиент PostgreSQL 16 для `restore-drill`, у каждого исполнителя — свой `TMPDIR` и свой
каталог пакетов pip (общий Python только на чтение), `ERP_TEST_WORKERS`, хук перед каждым job'ом (чистит их и
зависшие контейнеры) и еженедельную чистку Docker, кешей pip/npm и логов. Ещё — локальный прокси
`scripts/ci/connect-proxy.py` (служба `erp-ci-proxy`, только 127.0.0.1): путь провайдера к адресам GitHub Actions в
Azure теряет часть TCP-соединений целиком, исполнитель без прокси ждал бы 100 с, а job мог быть отменён до старта;
прокси повторяет соединение через 2 с. Исполнители и шаги job'ов ходят через него (`https_proxy` в `.env`).

```bash
tar -C scripts/ci -c . | ssh <учётка CI> 'mkdir -p ~/ci/src && tar -C ~/ci/src -x && bash ~/ci/src/prepare-runner.sh --restart'
```

Если job всё же упал не из-за кода (сеть, исполнитель) — перезапустить только упавшие: `gh run rerun <id> --failed`.

Изоляция: PostgreSQL в `services:` публикует 5432 на случайный порт loopback (адрес job берёт из
`job.services.postgres.ports`), данные — в tmpfs; каждый PostgreSQL-тест создаёт свою схему; рабочую копию чистит
`actions/checkout`.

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
