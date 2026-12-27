# Карточка проекта: следующий шаг, итог действия, одна «История» (обход 26.12.2026, F11)

Данные выдуманы. Макет — `history.html` на настоящих стилях ERP (снимает `shoot.mjs`), снимки готового экрана — `docs/screens/project-history-1227/`.

| | макет | было | стало |
|---|---|---|---|
| История, 18 КБ, 1366 | ![](mock-history-18kb-1366.png) | ![](../../screens/project-history-1227/before-history-18kb-1366.png) | ![](../../screens/project-history-1227/after-history-18kb-1366.png) |
| История, 18 КБ, 2560 | ![](mock-history-18kb-2560.png) | ![](../../screens/project-history-1227/before-history-18kb-2560.png) | ![](../../screens/project-history-1227/after-history-18kb-2560.png) |
| История, 1 КБ | ![](mock-history-1kb-1366.png) | ![](../../screens/project-history-1227/before-history-1kb-1366.png) | ![](../../screens/project-history-1227/after-history-1kb-1366.png) |
| Телефон | ![](mock-history-18kb-390.png) | ![](../../screens/project-history-1227/before-history-18kb-390.png) | ![](../../screens/project-history-1227/after-history-rows-390.png) |
| Всё отгружено | ![](mock-head-done-1366.png) | ![](../../screens/project-history-1227/before-head-done-1366.png) | ![](../../screens/project-history-1227/after-head-done-1366.png) |
| Обновлено из расчёта | ![](mock-head-done-1366.png) | ![](../../screens/project-history-1227/before-refreshed-1366.png) | ![](../../screens/project-history-1227/after-refreshed-1366.png) |
| Удаление | ![](mock-delete-1366.png) | ![](../../screens/project-history-1227/before-delete-1366.png) | ![](../../screens/project-history-1227/after-delete-1366.png) |

Остальные ширины (2560, 1920, 1366, 1024, 390) — рядом, под теми же именами.

## Разбор макета и что поменяли

- На 1366 длинная причина выталкивала «Кто» за край → «Было → стало» переносится, остальные колонки по содержимому.
- Пятнадцать замечаний обновления занимали пол-экрана → четыре первых строки, остальные — окном «Ещё N строк».
- На телефоне отборы ломались в две строки, текст обрезался → запись читается сверху вниз: что и когда, КБ, текст, кто.

## Чем готовый экран отличается от макета

- Поиск, «Фильтры», «Колонки», «Excel» — общая таблица ERP; отборы стоят строкой ниже поиска, а не рядом с ним; отбор без записей не показан.
- «Когда» жирным и закреплена при прокрутке вбок — первая колонка общей таблицы.
- Пустая КБ — «—», как во всех таблицах; промежуток «КБ1–КБ18» — от трёх подряд.
- На 2560 колонка «Было → стало» не шире своего текста, «Кто» стоит рядом с ним, а не у правого края.
