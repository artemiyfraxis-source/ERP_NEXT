# Доставка: адрес и получатель из справочника заказчика — макет 27.12.2026

Адрес и получателя не печатают, а выбирают из записей заказчика; вписать своё по-прежнему можно. Одно и то же поле — во всех
окнах доставки (`deliveryFields.tsx`). Организации, адреса и люди выдуманы. Макет — `mockup.html#<состояние>`, снимки —
`node shoot-mock.mjs`.

## Заказчик в справочнике, поля пусты

![Заказчик в справочнике, поля пусты, 1366](render/pick-1366.png)
![Заказчик в справочнике, поля пусты, 390](render/pick-390.png)

## Список адресов

![Список адресов, 1366](render/open-address-1366.png)
![Список адресов, 390](render/open-address-390.png)

## Выбрано

![Выбрано, 1366](render/chosen-1366.png)
![Выбрано, 390](render/chosen-390.png)

## Заказчик есть, записей нет

![Заказчик есть, записей нет, 1366](render/norecords-1366.png)
![Заказчик есть, записей нет, 390](render/norecords-390.png)

## Заказчика нет в справочнике

![Заказчика нет в справочнике, 1366](render/unknown-1366.png)
![Заказчика нет в справочнике, 390](render/unknown-390.png)

## Все состояния

| Состояние | 2560 | 1920 | 1366 | 1024 | 390 |
|---|---|---|---|---|---|
| Пусто: выбор из справочника | [2560](render/pick-2560.png) | [1920](render/pick-1920.png) | [1366](render/pick-1366.png) | [1024](render/pick-1024.png) | [390](render/pick-390.png) |
| Открыт список адресов | [2560](render/open-address-2560.png) | [1920](render/open-address-1920.png) | [1366](render/open-address-1366.png) | [1024](render/open-address-1024.png) | [390](render/open-address-390.png) |
| Адрес выбран, список получателей | [2560](render/open-contact-2560.png) | [1920](render/open-contact-1920.png) | [1366](render/open-contact-1366.png) | [1024](render/open-contact-1024.png) | [390](render/open-contact-390.png) |
| Адрес и получатель из справочника | [2560](render/chosen-2560.png) | [1920](render/chosen-1920.png) | [1366](render/chosen-1366.png) | [1024](render/chosen-1024.png) | [390](render/chosen-390.png) |
| Текст вписан руками | [2560](render/typed-2560.png) | [1920](render/typed-1920.png) | [1366](render/typed-1366.png) | [1024](render/typed-1024.png) | [390](render/typed-390.png) |
| Заказчик есть, записей нет | [2560](render/norecords-2560.png) | [1920](render/norecords-1920.png) | [1366](render/norecords-1366.png) | [1024](render/norecords-1024.png) | [390](render/norecords-390.png) |
| Заказчика нет в справочнике | [2560](render/unknown-2560.png) | [1920](render/unknown-1920.png) | [1366](render/unknown-1366.png) | [1024](render/unknown-1024.png) | [390](render/unknown-390.png) |
| Самовывоз | [2560](render/pickup-2560.png) | [1920](render/pickup-1920.png) | [1366](render/pickup-1366.png) | [1024](render/pickup-1024.png) | [390](render/pickup-390.png) |
| Читатель | [2560](render/reader-2560.png) | [1920](render/reader-1920.png) | [1366](render/reader-1366.png) | [1024](render/reader-1024.png) | [390](render/reader-390.png) |
| Сетка окна упаковки: выбрано | [2560](render/chosen-wide-2560.png) | [1920](render/chosen-wide-1920.png) | [1366](render/chosen-wide-1366.png) | [1024](render/chosen-wide-1024.png) | [390](render/chosen-wide-390.png) |
| Сетка окна упаковки: список | [2560](render/open-contact-wide-2560.png) | [1920](render/open-contact-wide-1920.png) | [1366](render/open-contact-wide-1366.png) | [1024](render/open-contact-wide-1024.png) | [390](render/open-contact-wide-390.png) |
| Сетка окна упаковки: вписано | [2560](render/typed-wide-2560.png) | [1920](render/typed-wide-1920.png) | [1366](render/typed-wide-1366.png) | [1024](render/typed-wide-1024.png) | [390](render/typed-wide-390.png) |

## Разбор макета (design-critique)

| Находка первого варианта | Важность | Решение |
|---|---|---|
| «Изменить в справочнике» у каждого поля: в узкой сетке упаковки подпись рвалась на две строки, поля съезжали | средне | обе ссылки вели в одну карточку — осталась одна, в строке о заказчике над полями |
| 390: два столбца по 150 px, список шире поля уходил за окно | критично | на телефоне один столбец, список по ширине поля |
| «Выбрать из справочника ▾» не помещалось в узкую колонку | средне | «Выбрать ▾» в строке подписи; в пустом поле — полностью |
| Телефон получателя выглядел обычным полем | мелко | тот же вид и отметка «из справочника»: он меняется вместе с получателем |

Отметка «из справочника» — только у текста записи; вписанное руками её не имеет.
