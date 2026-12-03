# Coax source research log

Historical research, copied verbatim from the project note. Current rules: [.claude/knowledge/memory/coax-data-sources.md](../../.claude/knowledge/memory/coax-data-sources.md).



Owner 14.10.2026: coax data (cables, connectors, specs, supplier articles) is taken from the suppliers' sites —
gsm-repiteri.ru, «Амел», kroks.ru, vegatel.ru («оттуда кстати и артикулы»).

- A reseller is a «Поставщик», never a «Производитель» (owner: «больше надо не производитель, а поставщик, но
  производителя тоже можно оставить»). On 14.10 the reseller text of 17 coax cables was moved to «Поставщик» (domain),
  the old text kept in «Источник данных».
- Connectors without a maker article must not carry the site's number in the name («а зачем мне номера?») — they are
  named by type / angle / mount / cable (PR #412).

- 15.10.2026 the owner named the THREE main coax-cable suppliers — АМЭЛ (amel.ru: жёсткие / полужёсткие / гибкие),
  Kroks (kroks.ru/shop/cable-rf) and gsm-repiteri.ru (cable, cable-75-om, cable-vegatel) — and said «всё остальное
  можно сносить». The coax-cable catalogue was reloaded from them (PR db-amel-coax-1015, 141 rows); cables outside the
  three were deleted unless a БД.КОАКС connector, a stock lot or a kit references them (15 kept). Deleted rows are
  in docs/data «Коакс кабели — удалено 15.10.csv».

- radiolab.ru is a datasheet source for connector interface dimensions (owner 19.10): per-series PDFs `radiolab.ru/ru/attach_file/<series>radiolab.pdf` (sma, n, bnc, tnc, uhf, mcx, mmcx, smb…), curl works, page 1 = «Габаритно-присоединительные размеры» (мм/inch tables; keep mm only). «Заглубление контакта» = body face → contact, read by tracing extension lines (SMA male E; female H+I+J).

- MIL-STD-348A (interface figures 301-2 BNC, 304-2 N, 311 SMB, 313 TNC; free, scanned): `curl -L` from Web Archive works from here —
  `https://web.archive.org/web/20260521052714id_/https://everyspec.com/MIL-STD/MIL-STD-0300-0499/download.php?spec=MIL-STD-348A.029180.pdf`
  (everyspec itself 403; `web.archive.org/cdx/search/cdx?url=everyspec.com/...&matchType=prefix` finds snapshots). Figures are
  images — render pages (PyMuPDF) and read the lines. No MCX/MMCX there (CECC). ГОСТ 13317-89 covers only precision air-line 7/3,5/2,4 mm — no N/TNC.
- MIL-STD-348A confirms (19.10): N socket F−E = 9,04…9,19 − 4,75…5,26; TNC and BNC socket G−J = 8,31…8,51 − 4,72…5,23. Plugs: nut front is not an
  interface dimension (TNC pin fig 313-1: nut M ≤ 1,98 mm ahead of REF, pin tip recessed F ≥ 0,15), SMB pin interface gives only depth ≥ 0,36.

- MIL-STD-348B (2014; SMB figs 311-1 pin / 311-2 socket with full min…max; no MCX/MMCX/UHF/FME in it): `curl -L -A "Mozilla/5.0" "https://web.archive.org/web/2026id_/https://everyspec.com/MIL-STD/MIL-STD-0300-0499/download.php?spec=MIL-STD-348B.051541.pdf"` (3,4 MB, 222 pages, fig 311 on pp. 79–81).
- Amphenol Connex catalogs, interface dimensions in mm: MCX `https://web.archive.org/web/2024id_/https://www.peigenesis.com/images/content/pei_tabs/amphenol/rf-series/connex/mcx.pdf` (p. 2 «Interface mating dimensions», plug and jack, full ranges); MMCX same path `…/connex/mmcx.pdf` (p. 2; jack face→REF only «2,60 min»); FME `…/connex/fme.pdf` (no interface page). peigenesis direct = 403 for curl, use the Web Archive `2024id_` form.
- TE catalog 1307191 MMCX (Web Archive `2024id_` of `te.com/commerce/DocumentDelivery/DDEController?Action=srchrtrv&DocNm=1307191_MMCX_Connectors&DocType=CS&DocLang=English&DocFilename=ENG_CS_1307191_MMCX_Connectors_0307.pdf`, p. 2): MMCX plug/jack drawing with mm — same one-sided numbers as Amphenol (jack face→REF 2,6 min, contact 1,05 max).
- Amphenol RF FME interface drawing (image only, letters A–G, no table; the table is radiolab's): `https://web.archive.org/web/2018id_/https://www.amphenolrf.com/media/wysiwyg/FME_Interface_Drawing.jpg`.
- Dead ends 19.10: mouser/farnell/te/octopart/times direct links 403 or HTML; Amphenol UHF catalog (farnell 1663862, Web Archive ok) has no interface drawing; IEC 61169-10/-36/-52 and CECC 22220 are paid.
- Legal-source pass 19.10 (MMCX, FME, UHF, SMB-male; nothing two-sided found, nothing written): IEC 61169-52 (MMCX) is paid (webstore.iec.ch/publication/22587), no free ГОСТ Р МЭК 61169-52 text surfaced; FME has no free interface sheet (Telegärtner datasheets 100025645/100025650, coax-connectors.com 22-007-A0-AA and SSB DB-093-00 give only mounting dimensions, no contact depth); Radiall MMCX/AEP PDFs 404 on guessed radiall.com paths, Web Archive CDX returned nothing; UHF: MIL-PRF-39012 slash sheets on everyspec are N/BNC series only (e.g. /1H = N plug), no UHF sheet, vendor sheets (Max-Gain 41004317/41004319) give only overall size. Next, if retried: everyspec MIL-PRF-39012 sheet index by series, Amphenol 83-1SP drawing, Rosenberger FME catalog by exact part number.
- Second legal pass 19.10 (nothing two-sided for MMCX/FME/UHF/SMB-male; nothing written). OPENED and read: Huber+Suhner MMCX sheet `static.mercateo.com/56/0ba581d7d9db4b0489666a9ef094c411/pdf/106768.pdf` (curl ok; interface table A–I + drawing: jack face→REF B ≤ 2,65 only, contact front→REF C 0,90…1,20; plug pin tip recess behind shell front C 0,00…0,25, shoulder→REF B ≥ 2,70, bore F ≥ 1,23); powertec portal series pages `portal.powertec.com.au/equipment/rf-communications/rf-connectors/rf-connector-series/{mmcx,fme,smb,uhf}` (curl ok; min/max tables + CAD drawings under /sites/default/files/2024-02/*.png, same numbers: MMCX jack K ≤ 2,69, h 0,90…1,20; FME plug f ≥ 2,50, jack d 2,50…2,60 / e ≥ 2,30, contact front not dimensioned; UHF plug E ≥ 0, jack B ≥ 0,03 / E ≥ 1,02; SMB socket depths all min or max only); MIL-STD-348A local copy pp. 51–52 (figs 311-1/311-2: socket face→REF ≤ 1,63, REF→contact ≥ 0,18, ≥ 2,97 — all one-sided). Note: 348A section 300 has no UHF (MIL-C-3643/3650 listed in the title, no UHF figure). Unreachable from here 19.10: Web Archive (503 «Temporarily Offline»), everyspec (403/000), amphenolrf.com / pasternack / radiall / times / TE / richardsonrfpd / digikey-hosted H+S PDFs (403), docs.cntd.ru (SSO redirect), meganorm search (empty), gostrf / gostinfo (timeout), rosenberger.com and hubersuhner.com product URLs (404, home pages 200 but no PDFs found).

- АМЭЛ connector pages (22.10) `amel.ru/products/coaxial_connectors/<series>/` — plain HTML tables «Наименование | Код заказа |
  Рабочая частота | КСВН | Вид соединителя | Применяемый кабель», curl ok, ~790 rows in the international series. Owner 22.10:
  skip AMEL's own production (`…-proizvodstvo`, Russian тип III/IX/ДКЗ); Chinese connectors are «у всех примерно одни», so these
  rows serve as class values (КСВН max + max frequency) for RUICHI etc., matched by series + вид + cable. See [[coax-vswr-acceptance]].
  Written to prod 22.10 (backup erp_2026-10-22_133756.dump, script docs/data «КОАКС — КСВ и АМЭЛ 22.10 запись в прод.py»):
  88 empty КСВ/частота cells filled (own supplier value first — only 2 Spinner pages had one; else АМЭЛ reference, worst КСВН /
  lowest frequency of the analog group), and 659 new rows of AMEL own production (SMA, N) + тип III / IX / DKZ, cable kinds only,
  a row per «Применяемый кабель» (51 of those cable names are not in БД.ПРОВ). No AMEL analog for UHF, Fakra, F, FME, mini-UHF,
  MHF1, CRC9 — their КСВ stays empty.

- RUICHI datasheets (ruichi.ru/files/Datasheet-RUICHI_raz_<series>-<hash>.pdf, image-only, one page) give no КСВ, only
  «Максимальная частота»: SMA 18, N 11, TNC 11, BNC 4, F 2 ГГц, UHF 300 МГц; ruichi.ru/upload/catalog.xlsx has КСВ only for antennas.
  23.10: RUICHI rows got the maker frequency (12 shop values overwritten), КСВ = АМЭЛ reference; top-up of 222 rows,
  backup erp_2026-10-23_201705.dump. Own rows without any КСВ source left: UHF 55, F 30, Fakra 14, SMA 10 (angled female),
  FME 7, СР-50 7, QMA 6, mini-UHF 5, CRC9/TS9 4, MHF1 3.

- 26.10 the 22–23.10 AMEL reference was WRONG for 182 КСВ / 80 частота cells: the cable was not matched (RG-402U / RG402 /
  SF141 not recognised), so «по серии и виду» took the worst of the whole group — SMA female on RG-402 got ≤1,41 from flexible-cable
  SMA-K* while AMEL's own semi-rigid SMA-KB3 is ≤1,30. Owner: «проверил только по одному типу и сразу присвоил всем — очень плохо».
  Rule now: an AMEL analog = same series + same вид (вилка/розетка, прямая/угловая, кабельная/фланцевая) + SAME cable or its true
  construction equivalent (RG-402 = UT141 = SF141 = SR141 = РК50-3-28/29; RG-405 = UT086 = SF085; EZ47 = UT047; NOT RG-141, NOT
  RG-8X = RG-8). No such AMEL part → the cell stays empty; never another cable's value. Rewritten on prod 26.10 (backup
  erp_2026-10-26_110045.dump, docs/data «КОАКС — КСВ референс по кабелю 26.10…»): 65 КСВ fixed, 117 withdrawn (5D/8D/10D-FB, 75-Ом
  RG-6/59, SMA on RG-213 …), 26 частота fixed, 54 withdrawn.

**How to apply:** coax cables come only from АМЭЛ / Kroks / gsm-repiteri; a new cable from elsewhere is an exception
to flag, not to add silently. Enrich from these first; fill only empty cells, write to prod per [[prod-reference-write]].
[[module-reference-db]]

- 01.12.2026 — кабели по изготовителю и артикулу (владелец: «надо учесть, чтобы выбирать какой провод»). Кабели цеха
  найдены в проде (только чтение): ЭТК коакс-сборок (`cableArt`), комплекты КБ (строки «Провод/Кабель» со ссылкой
  поставщика), партии склада. Все кабели ГСМ Репитеры, которые берёт цех, — Baltic Signal: спецификация на странице
  товара ГСМ — тот же PDF-паспорт, что у baltic-signal.ru (текст совпадает побайтно). Карточки изготовителя
  (`coax-cables.json`, поля `maker`/`article`/`type`/`rated_span`/`documents`; затухание — таблица паспорта «на 100 м»,
  условия +15…+30 °C; КСВН кабеля — «Возвратные потери ≥ 20 дБ»):
  - RG-58 C/U — BS1889 (ГСМ 1893; 831К. КБ1/КБ2): https://baltic-signal.ru/catalog/accessories/kabel/vch-cable-rg-58u/,
    паспорт https://baltic-signal.ru/upload/shop_3/1/1/4/item_1146/shop_property_file_1146_1409.pdf. Паспорт: «Рабочая
    частота 0–6000 МГц», затухание до 3000 МГц; страница: «лучшие показатели … до 3 ГГц» — в карточке 6 ГГц по паспорту
    (владелец 01.12: документ изготовителя главнее страницы; слова страницы — в примечании карточки). На 1800 МГц паспорт 77,20 дБ/100 м, страница 77,50 — взят паспорт.
  - RG-58 A/U — BS1872 (ГСМ 0448; 55МФ.): https://baltic-signal.ru/catalog/accessories/kabel/cable-rg-58-a-u/, паспорт
    …/item_1147/shop_property_file_1147_1410.pdf; 0–6000 МГц.
  - 5D-FB CCA PVC — BS1896 (ГСМ 0090; 447К.9, 800К., склад OLD.26.0000601): …/vch-cable-5d-fb-cca-chernyj/, паспорт
    …/item_1140/shop_property_file_1140_1403.pdf; 0–6000 МГц.
  - 8D-FB CCA PVC — BS1919 (ГСМ 0091; 447К.9, склад OLD.26.0000600): …/vch-cable-8d-fb-cca-chernyj/, паспорт
    …/item_1141/shop_property_file_1141_1404.pdf; 0–6000 МГц.
  - RG-316 — BS3036 (ГСМ 1951; 552К.5, 796К.2): …/kabel-rg-316-50-om/, паспорт …/1/5/5/item_1552/shop_property_file_1552_2576.pdf.
  - RG-405 (CF-086-50-FEP) — BS8046 (ГСМ 2602; 33МФ.2): …/kabel-rg-405-cf-086-50-fep/, паспорт
    …/1/6/6/item_1662/shop_property_file_1662_2998.pdf; 0–20 ГГц; оплётка, покрытая оловом (формуемый, не трубка M17/133).
  - RG-402 (CF-141-50-FEP) — BS2402 (ГСМ 2605; 70К.26.20): …/kabel-rg-402/, паспорт
    …/1/5/6/item_1567/shop_property_file_1567_2782.pdf; 0–34 ГГц.
  Без источника изготовителя (карточки не заведены): LMR-100 (708К. КБ11–14, страница Крокс
  `kabel-koaksialnyj-lmr-100-cu-solid-pe-tc-pvc-o` уходит на главную), RTK 031 (708К., SH-Link — паспорта нет, поиск
  нашёл только сборки TE/Linx на RTK 031 без затухания), RG1.37 (751К.2, 787К.2 — «Склад», изготовитель неизвестен),
  RG174 (34К.ЗЭП.5 — давальческий), партии склада «Кабель RG-405» LAIRMICROWAVE, «RG402 CF-141-50» (поставщик не указан;
  по названию похоже на Baltic Signal BS8043 — не подтверждено), «Кабель 5D-FB» (ГСМ 2278, «5D-FB CU для внешней
  прокладки»), Leoni-Dacar 302-4.
- 01.12.2026 — «КСВН по полосам» разъёмов (`coax-connector-vswr-bands.json`, ступени [{to_ghz, vswr}]): RUICHI КСВН не
  публикует. SMA-C58P (831К.) — аналог АМЭЛ, вилки кабельные прямые SMA под RG-58/U: SMA-ВКП-58-2-211 «0–12 ГГц, КСВН
  не более 1,15» (https://www.amel.ru/products/coaxial_connectors/vilki-kabelnye-pryamye-3876/sma_vkp_58_2_211/, pdf
  …/upload/iblock/16d/16d4635466b94962d33fe519428d159e.pdf) и SMA-ВКП-3.38-3-301 «0–12 ГГц, не более 1,2»
  (…/sma_vkp_3_38_3_301/, pdf …/upload/iblock/321/321143e9ce25c45f4fb3b9afee7ed409.pdf) → худший ≤1,2 до 12 ГГц.
  SMA-C174P на RG-316 — АМЭЛ SMA-ВКП-1,5.21-3-005 «0–12 ГГц, не более 1,15». N-111L / N-231L — АМЭЛ N-J3 / N-K3 «8 ГГц,
  ≤1,53» (RG-174/188/316). FAKRA/HFM Rosenberger и Amphenol 2FA1 — ступени из обратных потерь их паспортов (выписки
  25.10). Без источника: SMA-C316F (у АМЭЛ только RG-316S/RG-316D — другой кабель), 901-9610-3 Amphenol (КСВН на
  странице нет), разъёмы ГСМ под 5D-FB/8D-FB (N-111/5D, T-112/5D, T-112/8D, T-212/5D, T-A112/5D, RP-SMA 5D-FB — у
  ГСМ/Baltic Signal КСВН нет, у АМЭЛ нет деталей под 5D/8D-FB), Molex 73403-6270.
- 03.12.2026 — данные изготовителей по сверке #1086 (отчёт docs/data/coax-maker-data-2026-12-03.md). Открыто:
  MIL-DTL-17 slash sheets с DLA `landandmaritimeapps.dla.mil/Downloads/MilSpec/Docs/MIL-DTL-17/dtl17ss<N>.pdf` (напрямую
  302, копии Web Archive `2024id_`/`2025id_`) — Figure 2 max attenuation (в карточки типа), Figure 3 SRL (примечанием);
  M17/152-00001 не называет RG-316D — не применён. Caleb RTK 031 `calebcable.com/File/automotive/RTK%20031.pdf`
  (затухание 800–3000 МГц, без RL). Times LMR-100A `rfparts.com/old_site/pdf_docs/LMR/LMR-100A.pdf` (typical, без RL и
  частоты). Rosenberger `products.rosenberger.com/_ocassets/db/<PN>.pdf` — Insertion loss ≤ 0.1·√f (59K13O, AMK11D-Y),
  0.1 dB @ 1 GHz (59K25H). Amphenol RF серия SMA (Web Archive `2025id_` страницы `amphenolrf.com/rf-connectors/sma-connectors.html`):
  VSWR M39012 straight RG-174/316 1.15+.02f до 12,4 ГГц, IL .06√f. RUICHI листы серий: SMA 18 ГГц
  `ruichi.ru/media/feed/documents/0a/0a3965b2b1d9ac1c98e113880b3f3516.pdf`, TNC 11 ГГц `…/62/622563c9b8bd5d72c0d668aea68d6ecf.pdf`
  (старая ссылка листа SMA — 404). Промэлектроника 481202 — это RP-SMA-C58J (не SMA-C58J). Prysmian HF29E RG 223 —
  Return loss ≥27…≥20 дБ до 10 ГГц. Не открылись: molex.com (PS-89675-331), amphenolrf.com напрямую (403), JIS C 3501.
  Крокс на всех страницах разъёмов — одна фраза «КСВ<2 до 6 ГГц» (не спецификация артикула, не записано).
