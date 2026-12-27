"""Рендер «Где сейчас» — одна таблица КБ. Данные придуманы. python gen.py → now.html, shipped.html, menu.html"""
from pathlib import Path

HERE = Path(__file__).parent
CSS = """
:root{--bg:#f7fafa;--fg:#001a18;--card:#fff;--p:#00b09b;--mut:#5f6b85;--bd:#e2e4ea;--head:#f3f6f6;--zebra:#f3f6f7}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:13px/1.4 "Open Sans","Segoe UI",sans-serif;padding:24px 32px 24px 274px;font-variant-numeric:tabular-nums;position:relative}
body::before{box-sizing:border-box;content:"Меню ERP";position:absolute;inset:0 auto 0 0;width:240px;background:#fff;border-right:1px solid var(--bd);padding:24px;color:var(--mut)}
h1{font-size:22px;margin:0}h2{font-size:15px;margin:0}button,select{font:600 13px/1 inherit;font-family:inherit;border:1px solid var(--bd);background:#fff;border-radius:8px;padding:8px 12px;min-height:32px}
.pri{background:var(--p);border-color:var(--p);color:#fff}.lnk{border:0;background:none;color:var(--p);padding:0;min-height:0;font-weight:600}
.head{display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap}.end{margin-left:auto;display:flex;gap:8px}
.chip{display:inline-block;border-radius:12px;padding:1px 8px;font-size:12px;font-weight:500;background:#f0f1f5;color:#4b5a58;white-space:nowrap}
.ok{background:#e3f5e8;color:#15803d}.w{background:#fff1d6;color:#a16207}.i{background:#e3ecfb;color:#1d4e9e}
@media(min-width:641px) and (max-width:1439px){.strip{display:grid!important;grid-template-columns:repeat(4,1fr)}.strip div{border-bottom:1px solid var(--bd)}}.strip{display:flex;border:1px solid var(--bd);border-radius:8px;background:#fff;margin-bottom:16px;flex-wrap:wrap}.strip div{padding:8px 12px;border-right:1px solid var(--bd)}.strip div:last-child{border:0;flex:1}
.strip small{display:block;color:var(--mut);font-size:12px}.strip b,.strip .lnk{font-size:14px;line-height:20px}.strip .lnk{text-decoration:underline;text-underline-offset:3px}
.tabs{display:inline-flex;gap:2px;background:#e9eeee;border-radius:10px;padding:4px;margin-bottom:16px;flex-wrap:wrap}.tabs span{padding:6px 14px;border-radius:7px;font-weight:600;color:#4b5a58}.tabs .on{background:#fff;color:var(--p)}
.wrap{border:1px solid var(--bd);border-radius:8px;overflow:auto;background:#fff;margin-bottom:16px}table{border-collapse:collapse;width:100%}
th{background:var(--head);font-size:12px;font-weight:500;color:#3d4a5c;text-align:left;padding:6px 8px;border-bottom:1px solid var(--bd);line-height:15px}td{padding:2px 8px;border-bottom:1px solid #eef0f3;height:32px;white-space:nowrap}
tr:nth-child(even) td{background:var(--zebra)}.n{text-align:right}.mut{color:var(--mut)}.nm{white-space:normal;min-width:172px}.sep{border-left:1px solid var(--bd)}
td select{font-weight:500;height:24px;min-height:0;padding:0 6px;border-radius:12px;border-color:transparent;width:136px}
.pen{color:var(--mut);font-size:11px;border:0;background:none;padding:0 0 0 4px;min-height:0}.dots{padding:0 8px;min-height:26px}
.warnl{color:#a16207;font-weight:600}.bad{color:#b91c1c}.note{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;border:1px solid #f0d9a8;background:#fff8e8;border-radius:8px;padding:8px 12px;margin-bottom:12px}
.off td{color:var(--mut)}.off s{color:var(--mut)}.bar{display:flex;justify-content:space-between;padding:10px 12px;border-bottom:1px solid var(--bd)}
.menu{position:absolute;right:40px;top:262px;background:#fff;border:1px solid var(--bd);border-radius:8px;box-shadow:0 8px 24px #0002;padding:4px;display:grid;min-width:210px}.menu span{padding:8px 12px}.menu hr{width:100%;border:0;border-top:1px solid var(--bd);margin:4px 0}
@media(max-width:1500px){.opt{display:none}th,td{padding-left:6px;padding-right:6px}}
@media(max-width:1100px){th,td{padding-left:4px;padding-right:4px}td select{width:112px}body{padding:16px 18px}body::before{display:none}td{height:44px}.opt2{display:none}.first{position:sticky;left:0}.last{position:sticky;right:0}}
@media(max-width:640px){body{padding:12px}.strip{display:grid;grid-template-columns:1fr 1fr}.strip div{border-bottom:1px solid var(--bd)}.end{margin:0;width:100%}.end .pri{flex:1}
.kb{border:0;background:none}.kb table,.kb tbody{display:block}.kb thead{display:none}.kb tr{display:grid;grid-template-columns:repeat(3,1fr);gap:8px 12px;background:#fff;border:1px solid var(--bd);border-radius:8px;padding:10px 12px;margin-bottom:8px;position:relative}
.kb td{display:block;padding:0;border:0;height:auto;background:none!important;text-align:left}.kb td::before{content:attr(data-l);display:block;font-size:11px;color:var(--mut)}.kb .first,.kb .nm{grid-column:1/-1;font-size:14px;position:static}.kb .first::before,.kb .nm::before,.kb .last::before{display:none}.kb .last{position:absolute;right:8px;top:8px}.sep{border:0}.kb .st{grid-column:1/3}}
"""
SHIP = [
    ("PL802К.3-3", "КБ7, КБ8", "113", "i", "Упакована", "—", "—", "Внести данные…"),
    ("PL802К.3-2", "КБ1, КБ2 +11", "489", "ok", "Отгружена", "21.12.2026", "№ 41", "Загрузить УПД…"),
]


def dash(value):
    return value if value and value != "0" else '<span class="mut">—</span>'


def row(n, name, run, stage, kit, tc, kd, comp, work, gp, bad, wait, packed, sent, over=0, off=False):
    if off:
        return (f'<tr class="off"><td class="first"><s>КБ{n}</s></td><td class="nm"><s>{name}</s> <span class="chip">снята с заказа</span></td>'
                f'<td class="n" data-l="Тираж">{run}</td>' + "".join(f'<td class="{c}" data-l="{l}">{dash("")}</td>' for c, l in (
                    ("sep st", "Этап"), ("", "Комплектация"), ("", "ТК"), ("opt2", "КД"), ("n opt", "Позиций"), ("n sep opt", "Осталось"), ("n", "В работе"),
                    ("n", "На ГП"), ("n", "Брак"), ("n", "Ждёт упаковки"), ("n", "Упаковано"), ("n", "Отгружено"))) + '<td class="last n"><button class="dots">⋯</button></td></tr>')
    tone = {"Отгружено": "ok", "Упаковано": "ok", "Принято складом": "ok", "В работе": "i", "ОТК": "i", "Готово": "i", "Новый": ""}[stage]
    ktone = "ok" if kit == "набрана" else "w" if kit == "не отправлена" else "i"
    tclass = {"не проверена": "warnl", "с погрешностями": "bad"}.get(tc, "")
    left = max(int(run) - int(gp), 0)
    return (f'<tr><td class="first"><b>КБ{n}</b></td><td class="nm">{name}</td><td class="n" data-l="Тираж">{run}<button class="pen">✎</button></td>'
            f'<td class="sep st" data-l="Этап"><select class="chip {tone}"><option>{stage}</option></select></td>'
            f'<td data-l="Комплектация"><span class="chip {ktone}">{kit}</span></td><td data-l="ТК"><button class="lnk {tclass}">{tc}</button></td>'
            f'<td class="opt2" data-l="КД"><button class="lnk">{kd}</button></td><td class="n opt" data-l="Позиций">{comp}</td>'
            f'<td class="n sep opt" data-l="Осталось">{dash(str(left))}</td><td class="n" data-l="В работе">{dash(work)}<button class="pen">✎</button></td>'
            f'<td class="n" data-l="На ГП">{dash(gp)}</td><td class="n" data-l="Брак">{dash(bad)}</td><td class="n" data-l="Ждёт упаковки">{dash(wait)}</td>'
            f'<td class="n" data-l="Упаковано">{dash(packed)}</td><td class="n" data-l="Отгружено">{dash(sent)}{f" <span class=warnl>+{over}</span>" if over else ""}</td>'
            '<td class="last n"><button class="dots">⋯</button></td></tr>')


def page(title, chips, facts, tabs, note, rows, ships, button="", menu=""):
    strip = "".join(f"<div><small>{a}</small>{b}</div>" for a, b in facts)
    head = ('<th class="first">КБ</th><th>Наименование</th><th class="n">Тираж</th><th class="sep">Этап</th><th>Комплектация</th><th>ТК</th><th class="opt2">КД</th>'
            '<th class="n opt">Позиций</th><th class="n sep opt">Осталось</th><th class="n">В работе</th><th class="n">На ГП</th><th class="n">Брак</th><th class="n">Ждёт<br>упаковки</th>'
            '<th class="n">Упаковано</th><th class="n">Отгружено</th><th class="last"></th>')
    shipped = "".join(f'<tr><td><button class="lnk">{a}</button></td><td>{b}</td><td class="n">{c}</td><td><span class="chip {t}">{s}</span></td><td class="n">{d}</td><td>{u}</td><td class="n"><button>{x}</button></td></tr>'
                      for a, b, c, t, s, d, u, x in ships)
    return (f'<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>{CSS}</style><body>'
            f'<div class="head"><button>← Проекты</button><h1>{title}</h1>{chips}<span class="end"><button>Ещё ▾</button>{button}</span></div><div class="strip">{strip}</div>'
            f'<div class="tabs"><span class="on">Где сейчас</span><span>Спецификация</span><span>Снабжение</span><span>Генератор</span><span>ТК</span><span>История</span></div>{note}'
            f'<div class="wrap kb"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'
            f'<div class="wrap"><div class="bar"><h2>Отгрузки <span class="chip">{len(ships)}</span></h2><button class="lnk">Все на доске отгрузки →</button></div><table><thead><tr><th>PL</th><th>КБ</th><th class="n">Шт</th><th>Статус</th><th class="n">Отгружена</th><th>УПД</th><th></th></tr></thead><tbody>{shipped}</tbody></table></div>{menu}</body></html>')


def b(text, tone=""):
    return f'<b style="color:{tone}">{text}</b>' if tone else f"<b>{text}</b>"


def link(text):
    return f'<button class="lnk">{text}</button>'


NAME = "Кабельная сборка ПРМР.002.02.00000.{}.00"
ROWS = []
for n in range(1, 19):
    name, state = NAME.format(200 + n), n % 9
    if n <= 6 or n in (12, 13):
        ROWS.append(row(n, name, "60", "Отгружено", "набрана", "не проверена", "2 ▾", 10, "0", "60", "0", "0", "0", "60"))
    elif n in (7, 11, 16):
        ROWS.append(row(n, name, "60", "Упаковано", "набрана", "проверена", "2 ▾", 17, "0", "60", "0", "0", "58", "2"))
    elif n == 8:
        ROWS.append(row(n, name, "60", "В работе", "набрана", "не проверена", "2 ▾", 21, "2", "58", "1", "3", "52", "3"))
    elif n in (9, 10):
        ROWS.append(row(n, name, "60", "В работе", "набрана", "не проверена", "2 ▾", 6, "38", "22", "0", "0", "0", "22"))
    elif n in (14, 15):
        ROWS.append(row(n, name, "60", "В работе", "набирается", "с погрешностями", "1 ▾", 9, "10", "0", "0", "0", "0", "0"))
    elif n == 17:
        ROWS.append(row(n, name, "400", "Принято складом", "набрана", "не проверена", "2 ▾", 5, "0", "400", "0", "311", "0", "89"))
    else:
        ROWS.append(row(n, name, "60", "Новый", "не отправлена", "нет", "＋", 8, "0", "0", "0", "0", "0", "0"))
FACTS = [("Заказчик", link("ООО «Пример»")), ("Дедлайн", link("14.12.2026")), ("Осталось", b("просрочен 9 раб. дн.", "#b91c1c")), ("Приход комплектующих", "—"),
         ("Изготовлено", b("1 200 из 1 420")), ("Отгружено", b("643 из 1 420")), ("Дальше", b("Отправить на комплектацию")), ("Доставка", link("не задана"))]
CHIPS = '<span class="chip i">В работе ▾</span><span class="chip ok">ТК готова</span><span class="chip">КБ не набрана</span>'
MENU = '<div class="menu"><span>Открыть ТК</span><span>Проверка ТК: проверена</span><span>Проверка ТК: с погрешностями…</span><hr><span>Количества…</span><span>КД: 2 файла…</span><span>Изменить тираж…</span><hr><span style="color:#b91c1c">Снять с заказа…</span></div>'
PACK = '<div class="note"><span><b>Упаковка не разрешена:</b> КБ8, КБ17 — 314 шт на складе ГП.</span><button>Разрешить упаковку…</button></div>'
SEND = '<button class="pri">Отправить на комплектацию · 1 КБ</button>'
(HERE / "now.html").write_text(page("802К.3", CHIPS, FACTS, "", PACK, "".join(ROWS), SHIP, SEND), encoding="utf-8")
(HERE / "menu.html").write_text(page("802К.3", CHIPS, FACTS, "", PACK, "".join(ROWS[:7]), SHIP, SEND, MENU), encoding="utf-8")
SHIPPED = [("Заказчик", link("ООО «Пример»")), ("Дедлайн", link("31.12.2026")), ("Осталось", "—"), ("Приход комплектующих", "—"), ("Изготовлено", b("70 из 70")),
           ("Отгружено", b('70 из 70 <span class="warnl">+230</span>')), ("Дальше", b("Закрыть проект")), ("Доставка", link("СДЭК · Казань"))]
NOTE = '<div class="note"><span><b>Весь тираж отгружен:</b> 70 из 70 шт. Сверх тиража уехало 230 шт.</span><button>Закрыть проект…</button></div>'
(HERE / "shipped.html").write_text(page("801К.1", '<span class="chip i">Готово ▾</span><span class="chip">ТК не готова</span><span class="chip ok">КБ набрана</span>', SHIPPED, "", NOTE,
    row(1, "Кабельная сборка — жгут НВ4", "70", "Готово", "набрана", "нет", "1 ▾", 4, "0", "300", "0", "0", "0", "300", 230)
    + row(2, "Кабельная сборка — запасная", "10", "Новый", "", "", "", 0, "", "0", "", "", "", "", off=True), SHIP[1:]), encoding="utf-8")
