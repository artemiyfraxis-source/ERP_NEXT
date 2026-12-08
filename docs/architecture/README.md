# Архитектура по модулям

Индекс — [ARCHITECTURE.md](../../ARCHITECTURE.md): границы, сквозной поток, таблица модулей. Здесь — по файлу на модуль
(`<модуль>.md` — правила и решения, `<модуль>-notes.md` — команды и переменные для разработчика).

## Бывшие разделы ARCHITECTURE.md

До 08.12.2026 всё лежало одним файлом `ARCHITECTURE.md`; ссылки вида «ARCHITECTURE.md «раздел»» в коде, BACKLOG и
RUNLOG ведут сюда. Текст перенесён без правок.

| Раздел | Файл |
|---|---|
| Граница наследия, Целевая форма, Сквозной поток, Модули backend, Обновляемость | [ARCHITECTURE.md](../../ARCHITECTURE.md) |
| Направление: один проект — один трек | [project-track.md](project-track.md) |
| Порядок переноса (список этапов) | [docs/migration/transfer-order.md](../migration/transfer-order.md) |
| Порядок переноса: «Один шаблон на код операции», «Длины резки из расчёта» | [techcards.md](techcards.md) |
| Контракт заявок, Импорт позиций из расчёта (RQ-5) | [requests.md](requests.md) |
| Первый контур закупки и его подразделы (PR-…) | [procurement.md](procurement.md) |
| Приёмка и склад (SK-…), Импорт живых остатков (WH-IMPORT) | [warehouse.md](warehouse.md) |
| Таймер «Ожидание» → «Карантин», Историческая приёмка, Дозавоз `-Д`, Новый ВК `-ВN`, Возврат поставщику, Реквизиты УПД | [receiving.md](receiving.md) |
| Комплектация и выдача | [fulfillment.md](fulfillment.md) |
| Производственные задания | [production.md](production.md) |
| Готовая продукция и отгрузка | [shipping.md](shipping.md) |
| Справочники | [references.md](references.md) |
| Аудит, задания и уведомления | [operations.md](operations.md) |
| Навигация портала | [portal-navigation.md](portal-navigation.md) |
| Identity | [identity.md](identity.md) |

Разделы прежнего `README.md` о модулях — в `<модуль>-notes.md`; запуск, проверки, Google и база данных —
[docs/development.md](../development.md); вводная часть о переносе — [transfer-order.md](../migration/transfer-order.md).
