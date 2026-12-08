# Заявки — заметки для разработчика

Перенесено из `README.md` 08.12.2026 без правок. Архитектура модуля: [requests.md](requests.md).

## Нативный модуль заявок

Первый предметный срез находится в `backend/app/modules/requests`. Он уже
переносит обязательные поля SUPPLYMAP, разделение «назначение / проект», правила
категории и документа качества, расчёт приоритета и суммы, совместимый
`legacy_id`, номера назначения и контракт передачи в закупку.

Ручки `GET /api/requests/schema` и `POST /api/requests/validate` ничего не
записывают. `POST /api/requests` создаёт пачку по обязательному заголовку
`Idempotency-Key`, а `POST /api/requests/handoff` доступен только ролям
`buyer/admin` с правом `procurement:edit`. Инициатор всегда берётся из серверной
auth-сессии.

SQLAlchemy Unit of Work одним commit сохраняет агрегаты, audit и outbox.
SQLite используется только интеграционными тестами; эксплуатационный URL —
PostgreSQL через Psycopg 3. Без действующей Identity-сессии ручки отвечают
`401`, без права `edit` — `403`, а без `ERP_DATABASE_URL` — `503`.

Повтор сетевой команды передачи должен возвращать прежний результат по
`idempotency_key`. Создать новую закупочную ревизию сможет только отдельная
business-команда retransfer — обычный retry не размножает строки.

«Оформить заявку» → «Из расчёта» (как `openCalc`/`extractFromCalc` в SUPPLYMAP): оператор вставляет ссылку на
Google-таблицу расчёта, сервер читает лист «ЗКП» (A:T, отображаемые значения) и «ЗКЗ»!B2 через Google Sheets
API v4 от имени сервисного аккаунта Google. Ключ задаётся в `ERP_GOOGLE_SERVICE_ACCOUNT_JSON` — JSON-ключ
целиком или путь к файлу ключа (Google Cloud → IAM → Service Accounts → Keys → JSON; в проекте включить
Google Sheets API). Каждую таблицу расчёта нужно открыть на чтение («Читатель») для e-mail сервисного аккаунта
(`client_email` из ключа) — иначе ERP так и отвечает, называя этот e-mail. Без переменной `POST
/api/requests/import/calc` отвечает `503` с подсказкой, а в UI остаётся запасной путь — вставить диапазон листа
ЗКП вручную (`/api/requests/import/parse`). Новых пакетов не нужно: вход по JWT (RS256) сделан на `httpx`.

```powershell
$env:ERP_GOOGLE_SERVICE_ACCOUNT_JSON = 'C:\secrets\erp-calc-reader.json'
```
