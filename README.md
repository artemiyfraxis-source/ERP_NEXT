# Fraxis ERP Next

Рабочая ERP цеха кабельных сборок Fraxis. В эксплуатации с 05.10.2026 на собственном сервере цеха: живые остатки,
заказы и производство ведутся здесь. Поток одного заказа:
проект и техкарта (ЭТК) → заявка → закупка → приёмка и склад → комплектация и выдача в цех → производство и ОТК →
готовая продукция и отгрузка.

Репозиторий открыт ради бесплатного CI. Рабочих данных, ключей и адресов сервера в нём нет.

## Стек

- Backend: Python 3.12, FastAPI, SQLAlchemy, Alembic — модульный монолит (`backend/app/modules/<модуль>`,
  межмодульные сценарии — `backend/app/workflows`).
- Frontend: React + TypeScript на Vite; отдельная legacy-сборка для старых ТСД склада (Chrome 70).
- База: PostgreSQL 16 в эксплуатации; SQLite в тестах, на локальном preview и демо-стенде.
- Сервер: Docker Compose на одном сервере цеха; копии базы, пробный прогон миграций на копии перед обновлением.
- ПК цеха: агенты на PowerShell — печать этикеток, станки, измерения ВАЦ.

## Что где лежит

| Папка | Что внутри |
|---|---|
| `backend/` | приложение (`app/`), миграции Alembic (`migrations/`), тесты pytest (`tests/`) |
| `frontend/` | интерфейс; тесты vitest рядом с кодом в `src/` |
| `deploy/` | сервер: compose, обновление, копии, восстановление — [deploy/README.md](deploy/README.md) |
| `docs/` | [архитектура по модулям](docs/architecture/), [разработка](docs/development.md), аудиты, макеты экранов, история переноса |
| `scripts/` | помощники разработки и CI, демо-стенд (`scripts/demo/`), разовые импорты |
| `test/` | архитектурные тесты (границы модулей) и тесты серверных скриптов |
| `tools/` | агенты ПК цеха: [print-agent](tools/print-agent/README.md), [machine-agent](tools/machine-agent/), [vna-measure](tools/vna-measure/README.md) |

## Быстрый старт (Windows, PowerShell)

Нужны Python 3.12 и Node.js. Backend на чистой SQLite-базе:

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.lock.txt
$env:ERP_DATABASE_URL = 'sqlite+pysqlite:///preview.db'   # сначала база, потом миграции
$env:ERP_COOKIE_SECURE = '0'                              # cookie по HTTP на локальном стенде
$env:PYTHONUTF8 = '1'                                     # миграции печатают «→»
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.identity_admin create-user --login admin --email admin@example.local `
  --name "Администратор" --department "Администрация" --level superadmin   # пароль спросит сама
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8021
```

Интерфейс во втором окне — Vite на http://127.0.0.1:5176, запросы `/api` уходят на 8021:

```powershell
cd frontend
npm ci
npm run dev
```

В Linux/macOS то же самое через `.venv/bin/...` и `export` вместо `$env:`.

Демо-стенд с заполненными данными: `powershell -ExecutionPolicy Bypass -File scripts\demo\run-demo.ps1`
(свежая `backend/demo.db`, API 8021, интерфейс 5176, порты меняются параметрами `-ApiPort` / `-WebPort`;
вход — в [.claude/team/RULES.md](.claude/team/RULES.md), раздел «Testing»). `scripts/demo/run-demo.sh` пока
работает только в Linux: путь к Python в нём жёстко `.venv/bin/python`. Снимки экранов — `scripts/demo/shoot.mjs`.

Переменные окружения, PostgreSQL-тесты, Google-ключи — [docs/development.md](docs/development.md).

## Проверки

| Команда (из корня) | Что проверяет |
|---|---|
| `npm test` | архитектурные тесты (границы модулей, `module-map.json`, Dockerfile) и тесты скриптов CI |
| `npm run test:backend` | весь pytest backend через `backend/.venv` |
| `npm run test:frontend` | vitest, сборка интерфейса и сборка генератора ТК |
| `npm run test:deploy` | тесты серверных скриптов (bash) |
| `npm run check` | всё, кроме `test:deploy` |

Решает CI `check` на точном SHA головы PR: архитектура, backend в 10 частях, frontend в 3 частях, сборка,
миграции на PostgreSQL и учебное восстановление из копии. Каждое задание должно быть зелёным.
Проверка доказывает логику; экраны проверяются снимками, данные — репетицией на копии боевой базы.

## Документы

- [ARCHITECTURE.md](ARCHITECTURE.md) — индекс: границы, сквозной поток, таблица модулей со ссылками на
  [docs/architecture/](docs/architecture/) — один файл на модуль.
- [docs/development.md](docs/development.md) — переменные окружения, Google, PostgreSQL-тесты, база данных.
- [deploy/README.md](deploy/README.md) — сервер, обновление, копии и восстановление.
- [.claude/team/RULES.md](.claude/team/RULES.md) — общие правила двух разработчиков.
- [AGENTS.md](AGENTS.md), [CLAUDE.md](CLAUDE.md) — правила для ИИ-агентов.

## Как вносятся изменения

Только через pull request: ветка от свежего `main`, PR на русском, зелёный CI `check`, затем слияние и обновление
сервера кнопкой «Обновить сервер» (иначе обновление уходит само ночью). Прямой push в `main` запрещён. Схема базы
меняется только новой миграцией Alembic, уже влитые миграции не правятся. Порядок, владение ветками и выпуск —
[.claude/team/RULES.md](.claude/team/RULES.md).

## Лицензия и сторонний код

Файла лицензии в репозитории нет. Сторонний код и разрешения его авторов —
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
