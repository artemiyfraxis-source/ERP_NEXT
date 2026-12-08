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
cd erp\backend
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
`npm run dev` в `erp\frontend` — Vite откроется на порту 5176 и проксирует API
на 8021.

Приложение не создаёт таблицы само. Схема меняется только миграциями Alembic:
первая создаёт `requests`, `audit_events` и `outbox_messages`, вторая —
`procurement_lines`, третья — пользователей, права и сессии Identity, четвёртая —
поток счёта/оплаты, `receiving_lines` и складские партии `warehouse_lots`.
Пятая добавляет безопасную последовательность ручных складских партий, шестая —
заявки комплектации, их строки и привязки к партиям, седьмая — результаты
возврата комплекта и брака, восьмая — задания производства, снимки маршрутов,
назначения и календарь цеха. Девятая создаёт готовую продукцию и отгрузки,
десятая — карты справочников и снимок техопераций, одиннадцатая — персональные
уведомления и доступ к операционному журналу, двенадцатая — рабочие сессии,
коробки, неизменяемую выработку и связи производственного расхода, тринадцатая —
вход первой операции из выданных ГРН и сдачу последней коробки в ГРН готовой
продукции. Четырнадцатая добавляет ограничения конкурентного старта: у оператора
не может появиться две текущие работы или две открытые коробки одной операции.
Пятнадцатая создаёт изолированные записи брака и неизменяемые решения по ним.
Шестнадцатая добавляет серийные номера, ОТК, реестр СИ и отсечение брака ОТК от
остатка, который разрешено сдать в готовую продукцию.
Семнадцатая хранит append-only решения по браку ОТК, восемнадцая — карточки проектных ЭТК и ревизии,
девятнадцатая — атомарную библиотеку операционных карт, двадцатая — проекцию реестра и append-only журнал
производственного плана, двадцать первая — смену цеха и матрицу компетенций для авторасчёта заданий,
двадцать вторая — отдельные артикул/описание/серию склада, двадцать третья — структурированные
ручные этапы КБ и отметки проверки техкарт.
