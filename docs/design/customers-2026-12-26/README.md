# «Заказчики»: реестр и карточка — макет 26.12.2026

Владелец 25.12.2026: «этот справочник должен быть головой, а по итогу это наоборот свалка, куда падает инфа». Реестр больше
не показывает накопленный текст: в строке — реквизиты, счётчики и что осталось разобрать; сам разбор, адреса и получатели — в
карточке заказчика.

Все заказчики, ИНН, адреса и люди выдуманы. Макет — `mockup.html#<состояние>` на стилях ERP, снимки пяти ширин —
`node shoot-mock.mjs`, лежат в `render/<состояние>-<ширина>.png`.

## Реестр

![Реестр, 2560](render/register-2560.png)
![Реестр, 1920](render/register-1920.png)
![Реестр, 1366](render/register-1366.png)
![Реестр, 1024](render/register-1024.png)
![Реестр, 390](render/register-390.png)

## Карточка: есть накопленное

![Карточка: есть накопленное, 2560](render/card-unsorted-2560.png)
![Карточка: есть накопленное, 1920](render/card-unsorted-1920.png)
![Карточка: есть накопленное, 1366](render/card-unsorted-1366.png)
![Карточка: есть накопленное, 1024](render/card-unsorted-1024.png)
![Карточка: есть накопленное, 390](render/card-unsorted-390.png)

## Карточка: всё разобрано, не проверен

![Карточка: всё разобрано, не проверен, 2560](render/card-sorted-2560.png)
![Карточка: всё разобрано, не проверен, 1920](render/card-sorted-1920.png)
![Карточка: всё разобрано, не проверен, 1366](render/card-sorted-1366.png)
![Карточка: всё разобрано, не проверен, 1024](render/card-sorted-1024.png)
![Карточка: всё разобрано, не проверен, 390](render/card-sorted-390.png)

## История

![История, 2560](render/card-history-2560.png)
![История, 1920](render/card-history-1920.png)
![История, 1366](render/card-history-1366.png)
![История, 1024](render/card-history-1024.png)
![История, 390](render/card-history-390.png)

## Остальные состояния

| Состояние | 2560 | 1920 | 1366 | 1024 | 390 |
|---|---|---|---|---|---|
| реестр у читателя | [2560](render/register-reader-2560.png) | [1920](render/register-reader-1920.png) | [1366](render/register-reader-1366.png) | [1024](render/register-reader-1024.png) | [390](render/register-reader-390.png) |
| загрузка | [2560](render/register-loading-2560.png) | [1920](render/register-loading-1920.png) | [1366](render/register-loading-1366.png) | [1024](render/register-loading-1024.png) | [390](render/register-loading-390.png) |
| заказчиков нет | [2560](render/register-empty-2560.png) | [1920](render/register-empty-1920.png) | [1366](render/register-empty-1366.png) | [1024](render/register-empty-1024.png) | [390](render/register-empty-390.png) |
| нет связи | [2560](render/register-error-2560.png) | [1920](render/register-error-1920.png) | [1366](render/register-error-1366.png) | [1024](render/register-error-1024.png) | [390](render/register-error-390.png) |
| карточка у читателя | [2560](render/card-reader-2560.png) | [1920](render/card-reader-1920.png) | [1366](render/card-reader-1366.png) | [1024](render/card-reader-1024.png) | [390](render/card-reader-390.png) |
| проверен | [2560](render/card-verified-2560.png) | [1920](render/card-verified-1920.png) | [1366](render/card-verified-1366.png) | [1024](render/card-verified-1024.png) | [390](render/card-verified-390.png) |
| пустой заказчик | [2560](render/card-empty-2560.png) | [1920](render/card-empty-1920.png) | [1366](render/card-empty-1366.png) | [1024](render/card-empty-1024.png) | [390](render/card-empty-390.png) |
| в архиве | [2560](render/card-archived-2560.png) | [1920](render/card-archived-1920.png) | [1366](render/card-archived-1366.png) | [1024](render/card-archived-1024.png) | [390](render/card-archived-390.png) |
| чужая правка: отказ сервера | [2560](render/card-stale-2560.png) | [1920](render/card-stale-1920.png) | [1366](render/card-stale-1366.png) | [1024](render/card-stale-1024.png) | [390](render/card-stale-390.png) |
| замечание сервера после команды | [2560](render/card-notice-2560.png) | [1920](render/card-notice-1920.png) | [1366](render/card-notice-1366.png) | [1024](render/card-notice-1024.png) | [390](render/card-notice-390.png) |
| реквизиты, ошибка под полем | [2560](render/form-customer-2560.png) | [1920](render/form-customer-1920.png) | [1366](render/form-customer-1366.png) | [1024](render/form-customer-1024.png) | [390](render/form-customer-390.png) |
| адрес | [2560](render/form-address-2560.png) | [1920](render/form-address-1920.png) | [1366](render/form-address-1366.png) | [1024](render/form-address-1024.png) | [390](render/form-address-390.png) |
| получатель, отказ сервера | [2560](render/form-contact-2560.png) | [1920](render/form-contact-1920.png) | [1366](render/form-contact-1366.png) | [1024](render/form-contact-1024.png) | [390](render/form-contact-390.png) |
| «Это то же, что…» | [2560](render/form-same-2560.png) | [1920](render/form-same-1920.png) | [1366](render/form-same-1366.png) | [1024](render/form-same-1024.png) | [390](render/form-same-390.png) |
| вопрос перед архивом | [2560](render/confirm-archive-2560.png) | [1920](render/confirm-archive-1920.png) | [1366](render/confirm-archive-1366.png) | [1024](render/confirm-archive-1024.png) | [390](render/confirm-archive-390.png) |

## Разбор макета (design-critique) и что решено

| Находка первого варианта | Важность | Решение |
|---|---|---|
| 1024: кнопки разбора уходили за правый край таблицы | критично | длинное значение переносится, подписи колонок короче («Раз», «Проект») — действия видны на 1024 |
| 1366: «Разобрать N» — за правым краем реестра | критично | «Не разобрано» и «Проверен» стоят сразу после отправок; «Основной получатель» по умолчанию скрыт уже 1500 px, адрес — уже 1100 px (есть в «Колонках») |
| В ячейке получателя — имя и телефон | средне | одно значение в ячейке: имя; телефон в карточке |
| «Самовывоз» в колонке ТК | средне | самовывоз — способ доставки: в «ТК по умолчанию» его нет, накопленное «Самовывоз» можно только убрать |
| «Вид» первой колонкой: опознаватель строки — не значение | средне | первым стоит накопленное значение |
| Ответ команды над списком сдвигал бы строки под рукой | средне | ответ и отказ — в закреплённой нижней строке, рядом «Вернуть в «Не разобрано»» |
| 1024: главная кнопка во всю ширину окна | мелко | по содержимому справа; во всю ширину — только на телефоне |

Что держит взгляд: в реестре — название и «Разобрать N», в карточке — одна заливная кнопка следующего шага. Контраст
текста — токены ERP; на планшете кнопки не ниже 40 px.
