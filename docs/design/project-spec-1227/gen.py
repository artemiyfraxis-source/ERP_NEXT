"""Макет «Спецификации» проекта (числа, номера и заказчик выдуманы). python gen.py → spec.html; снимки — shoot.mjs."""
import re
from pathlib import Path

NAMES = ["201", "202", "203", "204", "205", "206", "207", "413", "414", "415", "416", "417", "440", "501", "502", "503", "504", "225"]
COUNT = [10, 6, 7, 10, 11, 11, 17, 21, 6, 10, 12, 6, 12, 18, 9, 7, 5, 8]
STALE = {"КБ7", "КБ10", "КБ14", "КБ15"}
rail = "".join(
    f'<li><button type="button" class="ps-kb" aria-current="{str(i == 6).lower()}" title="Кабельная сборка АБВГ.002.02.00000.{n}.00">'
    f'<b>КБ{i + 1}</b><span class="ps-kb-name">{n}.00</span><span class="ps-dots">'
    f'{"<i class=ps-dot></i>" if f"КБ{i + 1}" in STALE else ""}</span><span class="ps-kb-count">{c}</span></button></li>'
    for i, (n, c) in enumerate(zip(NAMES, COUNT)))
ROWS = [
    ("XT60U-F.G.Y", "Соединитель", "Корпус Amass XT60, 2 конт., розетка на кабель, жёлтый", "1", "60 шт", "PPM.26.000112 · резерв 60 из 60 шт", ""),
    ("НВИ 1,5-4", "Наконечник", "Наконечник НВИ 1,5-4 вилочный изолированный, красный", "2", "120 шт", "PPM.26.000340 · резерв 85 из 120 шт", "is-short"),
    ("ПВАМ 1,5 чёрный", "Провод", "Провод ПВАМ 1,50 мм² чёрный", "2", "120 м", "PPM.26.000208 · резерв 300 из 300 м", ""),
    ("ПВАМ 1,5 чёрный", "Провод", "Провод ПВАМ 1,50 мм² чёрный", "3", "180 м", None, ""),
    ("ПВАМ 0,5 красный", "Провод", "Провод ПВАМ 0,50 мм² красный", "0,35", "21 м", "", ""),
    ("43025-0400", "Соединитель", "Корпус Molex Micro-Fit 3.0, 4 конт., 2 ряда, розетка на кабель, чёрный", "1", "60 шт", "", ""),
    ("43030-0007", "Терминал", "Контакт Molex Micro-Fit 3.0, гнездо, 20–24 AWG, лужёный", "4", "240 шт", "PPM.26.000411 · резерв 240 из 240 шт", ""),
    ("ТУТ 6/3 белая", "Трубка", "Трубка термоусадочная ТУТ 6/3 мм, белая", "0,1", "6 м", "", ""),
    ("Маркировка", "Маркировка", "Маркировка", "2", "120 шт", "mark", ""),
]


def cell(lot, tone):
    if lot is None:
        return '<span class="ps-lot-shared">общий с первой строкой</span>'
    if lot == "mark":
        return '<span class="muted">в набор не идёт</span>'
    grn, _, held = lot.partition(" · ")
    inside = f'<span>{grn}</span> <span class="ps-held">{held}</span>' if lot else "выбрать со склада"
    return f'<button class="secondary small ps-lot {tone}">{inside}</button>'


rows = "".join(
    f'<tr><td class="key" data-label="Артикул КД"><b>{a}</b></td><td class="c-type" data-label="Тип">{t}</td><td data-label="Наименование"><textarea class="auto-textarea" rows="1">{n}</textarea></td>'
    f'<td data-label="Ссылка"><div class="kit-link"><input value="https://shop.example.ru/item/{i}"><a href="#">↗</a></div></td><td class="num" data-label="На 1 шт"><input value="{p}"></td>'
    f'<td class="num" data-label="На партию">{b}</td><td data-label="ГРН склада">{cell(lot, tone)}</td></tr>'
    for i, (a, t, n, p, b, lot, tone) in enumerate(ROWS))
CHANGES = [("КБ7", "REQ.26.0000170", [("Наконечник НВИ 1,5-4 вилочный изолированный, красный", "60", "120 шт"), ("Провод ПВАМ 0,50 мм² красный", "18", "21 м")]),
           ("КБ10", "REQ.26.0000173", [("Контакт Molex Micro-Fit 3.0, гнездо, 20–24 AWG, лужёный", "236", "240 шт")]),
           ("КБ14", "REQ.26.0000177", [("Трубка термоусадочная ТУТ 6/3 мм, белая", "4", "6 м")]),
           ("КБ15", "REQ.26.0000178", [("Корпус Amass XT60, 2 конт., розетка на кабель, жёлтый", "50", "60 шт")])]
recount = "".join(
    f'<tr class="{"ps-first" if i == 0 else ""}"><td data-label="">{f"<b>{kb}</b> · {no}" if i == 0 else ""}</td><td>{name}</td><td class="num" data-label="было">{was}</td><td class="num" data-label="нужно"><b>{need}</b></td></tr>'
    for kb, no, items in CHANGES for i, (name, was, need) in enumerate(items))
issue = '<li class="ps-all"><input type="checkbox" id="all"><label for="all">Все неотправленные: 14 КБ</label></li>' + "".join(
    f'<li class="{"muted" if i in (6, 9, 13, 14) else ""}">{"<span></span>" if i in (6, 9, 13, 14) else "<input type=checkbox checked>"}<strong>КБ{i + 1}</strong> <span>Кабельная сборка АБВГ.002.02.00000.{n}.00 · тираж 60</span>'
    f'<span class="issue-kb-state {"" if i in (6, 9, 13, 14) else "tone-warn"}">{"уже отправлена: REQ.26.00001" + str(70 + i) + " · Набирается" if i in (6, 9, 13, 14) else "не отправлена"}</span></li>'
    for i, n in enumerate(NAMES))
LOTS = [("ЦАР", "PPM.26.000208", "1", "Провод ПВАМ 1,50 мм² чёрный, бухта 500 м", "2A1", "310 м"), ("ЖУК", "PPM.26.000377", "", "Провод ПВАМ-1.5 черный", "Ж-14", "42,5 м")]
lots = "".join(f'<tr><td class="lot-wh">{w}</td><td class="lot-grn">{g}</td><td class="lot-pkg">{p}</td><td class="lot-name">{n}</td><td class="lot-loc">{l}</td><td class="num lot-avail">{a}</td><td class="lot-act"><button class="secondary small">Выбрать</button></td></tr>' for w, g, p, n, l, a in LOTS)


def window(name, title, body, foot, width):
    return (f'<div class="mock-over" id="{name}"><div class="mock-win" style="width:min({width}px,100%)"><header class="pw-head"><h2>{title}</h2><button class="pw-close">×</button></header>'
            f'<div class="pw-body">{body}</div><footer class="pw-foot">{foot}</footer></div></div>')


windows = window("recount", "Пересчитать заявки на комплектацию · 663К.9", f'<p class="page-sub">Заявки примут количества спецификации. Уже набранное остаётся за заявкой, недостающее встанет в ожидание.</p><table class="ps-recount"><thead><tr><th>КБ и заявка</th><th>Позиция</th><th class="num">Было</th><th class="num">Нужно</th></tr></thead><tbody>{recount}</tbody></table>', '<span class="pw-foot-end"><button class="secondary">Отмена</button><button class="primary">Пересчитать 4 заявки</button></span>', 960)
windows += window("issue", "Отправить на комплектацию · 663К.9", f'<div class="warning-inline">Проект отменён. Заявка всё равно встанет на доску комплектации.</div><p class="page-sub">По заявке на каждую отмеченную КБ. Позиции с ГРН встают в резерв, остальные ждут поставки.</p><ul class="issue-kbs">{issue}</ul><label>Дедлайн<input type="date" value="2027-01-15"></label>', '<span class="pw-foot-end"><button class="secondary">Отмена</button><button class="primary">Отправить: 14 КБ</button></span>', 760)
windows += window("lot", "ГРН для «Провод ПВАМ 1,50 мм² чёрный»", f'<p class="page-sub">Нужно на партию: 300 м — на 2 строки этого артикула (120 м + 180 м). Выбранный ГРН резервируется сразу при выборе.</p><input value="ПВАМ 1,5 чёрный"><div class="table-wrap"><table class="lot-table"><thead><tr><th>Склад</th><th>ГРН</th><th>Пакет</th><th>Наименование</th><th>Место</th><th>Доступно</th><th></th></tr></thead><tbody>{lots}</tbody></table></div>', '<span class="pw-foot-start"><button class="danger">Снять привязку</button></span>', 1152)

options = "".join(f"<option{' selected' if i == 6 else ''}>КБ{i + 1} · {n}.00 — {c} поз.{' · отличается' if f'КБ{i + 1}' in STALE else ''}</option>" for i, (n, c) in enumerate(zip(NAMES, COUNT)))
html = f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<link rel="stylesheet" href="../../../frontend/src/styles.css"><link rel="stylesheet" href="../../../frontend/src/projectCard.css"><link rel="stylesheet" href="../../../frontend/src/projectWindow.css"><link rel="stylesheet" href="../../../frontend/src/responsive.css"><link rel="stylesheet" href="../../../frontend/src/projectSpec.css">
<style>
body{{margin:0;background:var(--background)}} .mock{{display:grid;grid-template-columns:236px minmax(0,1fr)}} .mock-side{{background:var(--card);border-right:1px solid var(--border);padding:20px;color:var(--muted-foreground);font-size:13px}}
.mock-page{{padding:20px 32px;min-width:0}} .mock-head{{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin-bottom:12px}} .mock-head h1{{margin:0;font-size:22px}} .mock-head .end{{margin-left:auto;display:flex;gap:8px}}
.mock-tools{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:6px}} .mock-tools input{{width:320px;max-width:100%}} .mock-tools .end{{margin-left:auto;display:flex;gap:8px}}
table.mock-grid{{width:100%;table-layout:fixed;border-collapse:collapse;font-size:13px;background:var(--card)}} .mock-grid th{{font-size:12px;font-weight:500;color:var(--muted-foreground);text-align:left;padding:6px 8px;border-bottom:1px solid var(--border)}} .mock-grid td{{padding:3px 8px;border-bottom:1px solid var(--border);overflow-wrap:anywhere}} .mock-grid tr:nth-child(even) td{{background:var(--accent)}} .mock-grid :is(th,td).num{{text-align:right}}
.mock-over{{display:none;position:fixed;inset:0;background:rgba(0,26,24,.4);padding:24px;place-items:center;z-index:50}} .mock-win{{background:var(--card);border-radius:12px;max-height:92vh;display:flex;flex-direction:column}} .mock-win .pw-body{{overflow:auto}}
body[data-w=recount] #recount,body[data-w=issue] #issue,body[data-w=lot] #lot{{display:grid}}
.c-art{{width:138px}}col.c-type{{width:104px}}.c-link{{width:116px}}.c-lot{{width:180px}} @media(min-width:1900px){{.c-art{{width:190px}}.c-link{{width:300px}}.c-lot{{width:300px}}}} @media(max-width:1500px){{.c-type{{display:none}}}} @media(max-width:1100px){{.mock{{grid-template-columns:minmax(0,1fr)}}.mock-side{{display:none}}.mock-page{{padding:16px 20px}}}}
@media(max-width:720px){{.mock-page{{padding:12px}}.mock-grid,.mock-grid tbody,.mock-grid td{{display:block}}.mock-grid colgroup,.mock-grid thead{{display:none}}.mock-grid tr{{display:block;border:1px solid var(--border);border-radius:8px;margin-bottom:8px;padding:8px 12px}}.mock-grid td{{display:flex;gap:12px;align-items:center;border:0;background:none!important;padding:4px 0}}.mock-grid td::before{{content:attr(data-label);flex:0 0 104px;color:var(--muted-foreground);font-size:12px;text-align:left}}.mock-grid td.key::before{{content:none}}.mock-grid td>*{{flex:1;min-width:0}}.mock-over{{padding:0;place-items:stretch}}.mock-win{{border-radius:0;max-height:100vh}}}}
</style><body><div class="mock"><aside class="mock-side">Меню ERP</aside><main class="mock-page">
<div class="mock-head"><button class="secondary small">← Проекты</button><h1>663К.9</h1><span class="kit-status tone-work">В работе ▾</span><span class="end"><button class="secondary">Ещё ▾</button><button class="primary">Отправить на комплектацию</button></span></div>
<div class="seg-tabs"><button>Где сейчас</button><button>Состав</button><button class="on">Спецификация</button><button>Снабжение</button><button>Генератор</button><button>История · 22</button></div>
<div class="ps"><div class="ps-strip"><b>4 заявки на комплектацию отличаются от спецификации</b><span class="ps-jumps"><button class="link-button">КБ7</button><button class="link-button">КБ10</button><button class="link-button">КБ14</button><button class="link-button">КБ15</button></span><button class="secondary small">Пересчитать 4 заявки…</button></div>
<p class="ps-quiet">Изготовлены целиком: КБ16, КБ17, КБ18 — заявки REQ.26.0000179, REQ.26.0000180, REQ.26.0000181 отличаются от спецификации, но пересчитывать их не нужно.</p>
<div class="ps-body"><nav class="ps-rail" aria-label="КБ проекта"><div class="ps-rail-box"><div class="ps-rail-head"><span>КБ</span><span>поз.</span></div><ul class="ps-rail-list">{rail}</ul></div><ul class="ps-legend"><li><i class="ps-dot"></i>заявка отличается от спецификации</li></ul></nav>
<div class="ps-main"><div class="ps-pick"><button class="secondary" aria-label="Предыдущая КБ">‹</button><select>{options}</select><button class="secondary" aria-label="Следующая КБ">›</button></div>
<div class="ps-head"><h2>КБ7 · Кабельная сборка АБВГ.002.02.00000.207.00</h2><span class="muted">кол-во 60 · 9 позиций</span><span class="muted ps-status">сохранено 14:02</span></div>
<div class="ps-stale"><span>Заявка REQ.26.0000170 (Набирается) осталась со старым количеством: Наконечник НВИ 1,5-4 вилочный изолированный, красный — <b>было 60, нужно 120 шт</b>; Провод ПВАМ 0,50 мм² красный — <b>было 18, нужно 21 м</b></span><button class="secondary small">Пересчитать заявку</button></div>
<div class="mock-tools"><input placeholder="Поиск: артикул КД, наименование"><span class="end"><button class="secondary small">Фильтры</button><button class="secondary small">Колонки</button><button class="secondary small">Excel</button></span></div>
<table class="mock-grid"><colgroup><col class="c-art"><col class="c-type"><col><col class="c-link"><col style="width:76px"><col style="width:80px"><col class="c-lot"></colgroup><thead><tr><th>Артикул КД</th><th class="c-type">Тип</th><th>Наименование</th><th>Ссылка</th><th class="num">На 1 шт</th><th class="num">На партию</th><th>ГРН склада</th></tr></thead><tbody>{rows}</tbody></table>
</div></div></div></main></div>{windows}
<script>const q=new URLSearchParams(location.search);document.body.dataset.w=q.get("w")||"";
if(q.get("n")==="1"){{document.querySelector(".ps-body").classList.add("is-single");document.querySelectorAll(".ps-rail,.ps-pick,.ps-strip,.ps-quiet").forEach(e=>e.remove())}}
document.querySelectorAll("textarea").forEach(e=>{{e.style.height="auto";e.style.height=e.scrollHeight+2+"px"}})</script></body></html>"""
html = re.sub(r"(\d) (шт|м)\b", "\\1&nbsp;\\2", html)
(Path(__file__).parent / "spec.html").write_text(html, encoding="utf-8", newline="\n")
