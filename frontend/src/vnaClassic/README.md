# Старое окно стенда ВАЦ — удалить после проверки нового окна на приборе

Застывшая копия окна с `main` на 23.12.2026 (`7d23715e9`, до PR #1578): свои клиент API, модели и стили. Открывается по «···» → «Старое
окно» или `?vna=classic`, грузится только тогда. Код не правим: изменены
лишь пути импортов, `:where(.vna-classic)` перед каждым селектором и имена классов из своих двух таблиц (`vna-…` → `vnac-…`, чтобы новые
стили их не задевали); `VnaStand.css` и `VnaWizard.css` подключает `VnaClassic.tsx` — раньше
общих таблиц, иначе они перебили бы `styles.css`.

Удалять вместе: эту папку, `vnaWindowChoice.ts` с тестом `VnaClassic.test.tsx`, выбор в `PlanarWork` (`AnalyserCard.tsx`) и
`onClassic` в `VnaBench.tsx`.

Не из `main`: в `VnaBench.tsx` — `fresh` (изделие выбирают заново), `gone` (закрытое окно ничего не шлёт), `onChosen` (изделие
выбрано) и `useTyped` / `useByHand` из `../vnaTyped.ts` (он же в `VnaConfigurator.tsx`: что набрано и пропадёт), и сам `VnaClassic.*`;
съёмка эталонной кривой (`isCurveRun` в `vnaBenchWorkflow.ts`, #1655) — не проверка, ведёт её новое окно: так считают `ChecksPanel`, `benchMainAction` и «Повторить»
(`retriesChosen`, `VnaBenchFailure.tsx`), и об этом говорят отказы, которые советуют снять кривую (`PLAN_HINTS`); `ActiveCheck` говорит о совмещённом применении перехода (14.7.2). Рядом — тесты окна с `main` в том же
виде (пути импортов и имена классов); вне папки удалить ещё `VnaWindowGuard.tsx`, `vnaTyped.ts`, `VnaGone.test.tsx` с их тестами, `fresh`, `onChosen` и `useTyped` в новом окне, и `vna` в `MachinesPage.tsx`.
