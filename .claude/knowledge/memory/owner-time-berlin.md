---
name: owner-time-berlin
description: "Owner lives and works in Berlin — all times and deadlines in Berlin time, never MSK; Git Bash TZ prints UTC"
metadata:
  type: user
---

Owner 17.11.2026: «я по берлину живу и работаю там же» — deadlines («до 5 утра»), shifts and times in chat are Berlin time.
Don't convert to or mention MSK in replies (the «MSK» in older repo notes about the release schedule is the server's
setting, not the owner's clock).
Git Bash on this PC has no tz database: `TZ=Europe/Moscow date` silently prints UTC — I once reported «03:52 МСК» at 04:52
Berlin. Get local time with PowerShell: `[TimeZoneInfo]::ConvertTimeBySystemTimeZoneId((Get-Date), 'W. Europe Standard Time')`.

**Owner 22.12.2026**, when told that a request's overdue days were counted «по московскому дню с сервера»: «нет, все ПК
что есть надо переводить на Берлин». The ONE time of the whole system is Europe/Berlin: the ERP's «today» and every
time it shows or prints, the server's operating system, the database session, the shop PCs. Moscow time is not the shop
time and is not a fallback. **How to apply:** new code takes the shop zone from the one helper (never a hard-coded
zone, never the browser's clock); a lane that touches dates is tested under `TZ=Europe/Berlin` and `TZ=UTC`, with a
daylight-saving day; never present a «Moscow day» as correct. Issued documents keep the date they were issued with.
