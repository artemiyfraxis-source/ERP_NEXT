# Реестры на широком экране, вопрос перед потерей введённого — до и после (демо-стенд, 22.12.2026)

Демо-данные стенда. Общие компоненты: `DataTable` (`grow`), `PageWindow` (`dirty`), `useConfirm`. Экраны не правились.

Колонка с `grow` раньше забирала всю свободную ширину экрана. Теперь она не шире своего самого длинного текста + 24 px,
остаток уходит в пустую колонку справа: статус и кнопка стоят рядом с названием. Места не хватает — всё как было.

## 2560

| До | После |
|---|---|
| Приёмка: «Наименование» 1350 px ![](receiving-2560-before.png) | 301 px ![](receiving-2560-after.png) |
| Комплектация, таблица: «Назначение» 1464 px ![](kitting-table-2560-before.png) | 121 px ![](kitting-table-2560-after.png) |
| Заявки: «Наименование» 1478 px ![](requests-2560-before.png) | 348 px ![](requests-2560-after.png) |
| Реестр изделий: «Изделие» 1653 px ![](registry-2560-before.png) | 259 px ![](registry-2560-after.png) |
| Ресурсное планирование, «Цех сейчас» ![](production-2560-before.png) | ![](production-2560-after.png) |
| Проекты: «Блокер» 930, «Дальше» 416 px ![](projects-2560-before.png) | 368 и 178 px ![](projects-2560-after.png) |
| Уведомления: «Событие» 1666 px ![](notifications-2560-before.png) | 616 px ![](notifications-2560-after.png) |
| Паспорта по проектам: «Заказчик» 1866 px ![](passports-2560-before.png) | 166 px ![](passports-2560-after.png) |

Последняя колонка таблицы — глазом разницы нет (пустота и раньше была справа), ширина колонки другая:

| До | После |
|---|---|
| План и факт: «Отклонение» 1406 px ![](plan-fact-2560-before.png) | 247 px ![](plan-fact-2560-after.png) |
| Норма и факт: «Предложение» 1174 px ![](norm-fact-2560-before.png) | 245 px ![](norm-fact-2560-after.png) |

## 1366

Новой прокрутки вбок нет ни у одной таблицы. Приёмка и Заявки прокручивались и раньше (68 и 40 px) — это их состав колонок.

| До | После |
|---|---|
| Приёмка — без изменений ![](receiving-1366-before.png) | ![](receiving-1366-after.png) |
| Комплектация: 270 px ![](kitting-table-1366-before.png) | 121 px ![](kitting-table-1366-after.png) |
| Реестр изделий: 459 px ![](registry-1366-before.png) | 259 px ![](registry-1366-after.png) |
| Паспорта: 672 px ![](passports-1366-before.png) | 166 px ![](passports-1366-after.png) |
| Ресурсное планирование ![](production-1366-before.png) | ![](production-1366-after.png) |
| План и факт — без изменений ![](plan-fact-1366-before.png) | ![](plan-fact-1366-after.png) |
| Норма и факт — без изменений ![](norm-fact-1366-before.png) | ![](norm-fact-1366-after.png) |

Без изменений: [Заявки](requests-1366-after.png) · [Проекты](projects-1366-after.png) · [Уведомления](notifications-1366-after.png).

## Без `grow` — не изменились (контроль)

«Главная» — своя таблица, не `DataTable`; её ширину уже поправил #1600 (снимки — на `main` с ним).

| 2560 до | 2560 после |
|---|---|
| Главная ![](home-2560-before.png) | ![](home-2560-after.png) |
| Техкарты проектов ![](techcards-2560-before.png) | ![](techcards-2560-after.png) |
| Склад ![](stock-2560-before.png) | ![](stock-2560-after.png) |

1366: [Главная](home-1366-after.png) · [Техкарты](techcards-1366-after.png) · [Склад](stock-1366-after.png).

## Окна (экраны их пока не используют)

| `PageWindow dirty` | `useConfirm` | `useConfirm`, `danger` |
|---|---|---|
| ![](win-dirty.png) | ![](win-confirm.png) | ![](win-danger.png) |

Окно с таблицей («Отметить напечатанные вне ERP», 1366): ширина окна стоит, «Состояние» рядом с «Надписью».

![](win-marking-outside-1366.png)
