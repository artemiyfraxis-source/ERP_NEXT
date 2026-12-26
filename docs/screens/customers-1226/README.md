# «Заказчики» после переделки — снимки демо-стенда 26.12.2026

Все организации, ИНН, адреса и люди выдуманы (`scripts/demo/seed_demo.py`, шаг «9c. Заказчики»). Макет — [docs/design/customers-2026-12-26](../../design/customers-2026-12-26/README.md).

| Состояние | 2560 | 1920 | 1366 | 1024 | 390 |
|---|---|---|---|---|---|
| Реестр | [2560](register-2560.png) | [1920](register-1920.png) | [1366](register-1366.png) | [1024](register-1024.png) | [390](register-390.png) |
| Отбор «В архиве» | [2560](register-archive-2560.png) | [1920](register-archive-1920.png) | [1366](register-archive-1366.png) | [1024](register-archive-1024.png) | [390](register-archive-390.png) |
| Есть накопленное | [2560](card-unsorted-2560.png) | [1920](card-unsorted-1920.png) | [1366](card-unsorted-1366.png) | [1024](card-unsorted-1024.png) | [390](card-unsorted-390.png) |
| Разобран и проверен | [2560](card-verified-2560.png) | [1920](card-verified-1920.png) | [1366](card-verified-1366.png) | [1024](card-verified-1024.png) | [390](card-verified-390.png) |
| История | [2560](card-history-2560.png) | [1920](card-history-1920.png) | [1366](card-history-1366.png) | [1024](card-history-1024.png) | [390](card-history-390.png) |
| Пустой заказчик | [2560](card-empty-2560.png) | [1920](card-empty-1920.png) | [1366](card-empty-1366.png) | [1024](card-empty-1024.png) | [390](card-empty-390.png) |
| В архиве | [2560](card-archived-2560.png) | [1920](card-archived-1920.png) | [1366](card-archived-1366.png) | [1024](card-archived-1024.png) | [390](card-archived-390.png) |
| Читатель | [2560](card-reader-2560.png) | [1920](card-reader-1920.png) | [1366](card-reader-1366.png) | [1024](card-reader-1024.png) | [390](card-reader-390.png) |
| Чужая правка: отказ | [2560](card-refusal-2560.png) | [1920](card-refusal-1920.png) | [1366](card-refusal-1366.png) | [1024](card-refusal-1024.png) | [390](card-refusal-390.png) |
| Накопленное с ошибкой | [2560](form-value-error-2560.png) | [1920](form-value-error-1920.png) | [1366](form-value-error-1366.png) | [1024](form-value-error-1024.png) | [390](form-value-error-390.png) |
| Реквизиты, ошибка под полем | [2560](form-customer-error-2560.png) | [1920](form-customer-error-1920.png) | [1366](form-customer-error-1366.png) | [1024](form-customer-error-1024.png) | [390](form-customer-error-390.png) |
| Новый адрес | [2560](form-address-2560.png) | [1920](form-address-1920.png) | [1366](form-address-1366.png) | [1024](form-address-1024.png) | [390](form-address-390.png) |
| Вопрос перед архивом | [2560](confirm-archive-2560.png) | [1920](confirm-archive-1920.png) | [1366](confirm-archive-1366.png) | [1024](confirm-archive-1024.png) | [390](confirm-archive-390.png) |

Только 1366: [замечание сервера](card-notice-1366.png), [«Это то же, что…»](form-same-1366.png), [получатель добавлен — у других его написаний появилось «Это то же, что…»](card-half-1366.png), [скан сканером не принят](card-scan-refused-1366.png).

## Макет и готовое рядом (слева макет)

### Реестр

![Реестр, 1366](compare-register-1366.png)
![Реестр, 390](compare-register-390.png)

Ещё: [1920](compare-register-1920.png), [1024](compare-register-1024.png)

### Есть накопленное

![Есть накопленное, 1366](compare-card-unsorted-1366.png)
![Есть накопленное, 390](compare-card-unsorted-390.png)

Ещё: [1920](compare-card-unsorted-1920.png), [1024](compare-card-unsorted-1024.png)

### Проверен

![Проверен, 1366](compare-card-verified-1366.png)
![Проверен, 390](compare-card-verified-390.png)

Ещё: [1920](compare-card-verified-1920.png), [1024](compare-card-verified-1024.png)

### История

![История, 1366](compare-card-history-1366.png)
![История, 390](compare-card-history-390.png)

Ещё: [1920](compare-card-history-1920.png), [1024](compare-card-history-1024.png)

## Чем готовое отличается от макета

- «Проверка»: рядом с фактом — «Отметить» / «Снять отметку». Вторую ТК разбирать не обязательно, а с ней главная кнопка осталась бы «Разобрать» навсегда.
- Реестр от 1600 px занимает всю ширину: лишнее место — названию, адресу и получателю.
- У таблиц карточки справа свободная полоса: ширину по содержимому задаёт общая таблица ERP, действия стоят рядом с данными, а не у края окна.
- Колонка кнопок подписана «Действия»: общей таблице нужен заголовок.
- История: накопленное — одной строкой «адрес: …» вместо трёх («вид», «значение», «запись»); «Заказчик отмечен проверенным» и «Отметка «проверен» снята» — своими словами.
- «Основной получатель» спрятан уже 1600 px (в макете — уже 1500): на 1536 десять колонок не помещались.
- На телефоне строка таблицы — карточка общей таблицы: значения справа, пустые поля не показаны.
