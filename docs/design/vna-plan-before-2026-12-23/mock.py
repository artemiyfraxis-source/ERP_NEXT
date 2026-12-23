"""Рендеры: где живёт план замера до калибровки. python mock.py → mock-<вариант>.html. Данные выдуманные."""
CSS = """
*{box-sizing:border-box;margin:0}body{font:14px "Segoe UI",sans-serif;color:#001a18;background:#9aa8a6;padding:10px}
.w{background:#fff;border-radius:12px;display:grid;grid-template-columns:300px 1fr;grid-template-rows:56px 1fr;height:calc(100vh - 20px);overflow:hidden}
.head{grid-column:1/-1;display:flex;gap:24px;align-items:center;padding:10px 16px;border-bottom:1px solid #e2e4ea;height:56px}.head b{font-size:16px}
.head i{margin-left:auto;font-style:normal;border:1px solid #e2e4ea;border-radius:8px;padding:9px 60px 9px 12px;color:#5f6b6d}
.l{border-right:1px solid #e2e4ea}.lamp{background:#e9eeed;padding:14px 16px;font-size:20px;font-weight:600}.lamp.warn{background:#f0b44c}.lamp.bad{background:#b3261e;color:#fff}
.steps{padding:14px 16px;display:grid;gap:10px;line-height:1.35}.steps p{color:#5f6b6d}.steps p.on{color:#001a18;font-weight:600}
.key{margin:4px 16px;height:54px;border:0;border-radius:8px;background:#00b09b;color:#fff;font:600 15px "Segoe UI";width:calc(100% - 32px)}.key.off{background:#e4e8e8;color:#84908f}
.r{overflow:auto}.item{display:flex;gap:32px;padding:10px 16px;border-bottom:1px solid #e2e4ea}.item small,.cap{color:#5f6b6d;font-size:12px;display:block}.item b{color:#146a5c;font-size:18px}
.s{position:relative;background:#f3f6f6;border-bottom:1px solid #e2e4ea;padding:8px 16px 10px}.s h4{font-size:13px;font-weight:600;margin-bottom:6px;display:flex;gap:12px;align-items:baseline}.s h4 span{font-weight:400;color:#5f6b6d}
.row{display:flex;align-items:stretch;gap:0}.p{width:46px;background:#001a18;color:#fff;border-radius:6px;font-weight:600;text-align:center;padding:10px 0;font-size:12px;height:44px;align-self:start}
.a{flex:0 0 128px;padding:4px 8px;font-size:12px;line-height:1.5}.a b{display:block;border:1.5px solid #5b666e;border-radius:4px;background:#fff;text-align:center;font-size:12.5px;padding:3px;margin-bottom:5px}
.a.in{background:#e4eae9}.a.put{outline:1.5px dashed #c98a1c;outline-offset:-3px;border-radius:6px;background:#fff}.a.put em{font-style:normal;color:#9a6400;font-weight:600;display:block}.a a{color:#0a7567;font-weight:600}
.m{flex:1;text-align:center;font-size:12px;padding-top:4px}.m b{display:inline-block;border:1.5px solid #146a5c;border-radius:4px;padding:3px 34px;font-size:12.5px;margin-bottom:5px}.m b.g{border-style:dashed;color:#5f6b6d}
.pl{width:0;border-left:2px dashed #5b666e}.f{display:grid;grid-template-columns:150px 1fr;gap:6px 16px;padding:12px 16px;line-height:1.45}.f dt{color:#5f6b6d}.bad{color:#b3261e}.warn{color:#9a6400}
table{border-collapse:collapse;width:calc(100% - 32px);margin:10px 16px;font-size:13px}th{color:#5f6b6d;font-weight:500;font-size:12px;text-align:left}td,th{padding:7px 10px 7px 0;border-bottom:1px solid #e2e4ea}
.seg{display:inline-flex;background:#e9eeed;border-radius:8px;padding:3px}.seg span{padding:7px 16px;border-radius:6px}.seg .on{background:#fff;font-weight:600;color:#0a7567}
"""
def a(num, art, ser, grn, extra="", cls=""):
    return f'<div class="a {cls}"><b>{num}</b>{art}<br>{ser}<br>{grn if grn else "<span class=warn>ГРН не задан</span>"}{extra}</div>'
IN1 = a("ВО.918", "C50SMNM.2", "TST-0417", "FRX.26.901204", "", "in") + a("ВО.912", "ADP1A-35M-35F", "TST-912", "FRX.26.901190", "", "in")
IN2 = a("ВО.913", "ADP1A-35M-35F", "TST-913", "FRX.26.901191", "", "in") + a("ВО.919", "C50SMNM.2", "TST-0418", "", "", "in")
PUT = lambda n, s, g, side: a(n, "ADP1A-35F-35F", s, g, f"<em>поставить</em>стороной {side} к порту<br><a>Другой</a>", "put")
CAL = f'<div class="row"><div class="p">порт 1</div>{IN1}<div class="pl"></div><div class="m"><b class="g">АКМ</b><br>ACM2520-111, к обоим портам</div><div class="pl"></div>{IN2}<div class="p">порт 2</div></div>'
KB = f'<div class="row"><div class="p">порт 1</div>{IN1}<div class="pl"></div>{PUT("ВО.914","TST-914","FRX.26.901193",1)}<div class="m"><b>А — FRX.990К.КБ2.3 — Б</b><br>SMA-C316P · SMA-C316P</div>{PUT("ВО.915","TST-915","",2)}<div class="pl"></div>{IN2}<div class="p">порт 2</div></div>'
FACTS = '<dl class="f"><dt>Поправка</dt><dd>учтётся на ВО.914 и ВО.915: файлы покрывают 1–6 000 МГц</dd><dt>Переходы портов</dt><dd>на кабелях — изделие встаёт через ВО.914 и ВО.915</dd></dl>'
def page(body, lamp="Сеанс не открыт", tone="", key="Открыть сеанс для КБ"):
    return f"""<!doctype html><meta charset="utf-8"><style>{CSS}</style><div class="w"><div class="head"><b>ВАЦ ВО.902</b><span class="cap">Planar S50180</span><span>Связь <b style="font-size:14px">есть</b></span><i>Скан или номер</i></div>
<div class="l"><div class="lamp {tone}">{lamp}</div><div class="steps"><p class="on">1&nbsp; Приготовить ВО.914 и ВО.915</p><p>2&nbsp; Открыть сеанс, подключить АКМ и откалибровать</p><p>3&nbsp; Поставить ВО.914 и ВО.915, измерить</p></div><button class="key">{key}</button></div>
<div class="r"><div class="item"><div><small>Изделие</small><b>FRX.990К.КБ2.3</b></div><div><small>Наименование</small>Сборка SMA вилка – SMA вилка, RG-316, 300 мм</div><div><small>Норма КСВН</small>≤ 1,35</div><div><small>Полоса</small>1–6 000 МГц</div></div>{body}</div></div>"""
A = f'<div class="s"><h4>Калибровка <span>подключить сейчас</span></h4>{CAL}</div><div class="s" style="background:#fff"><h4>Замер <span>поставить после калибровки — приготовьте заранее</span></h4>{KB}</div>{FACTS}'
T = "".join(f"<tr><td>{'</td><td>'.join(r)}</td></tr>" for r in [("порт 1", "<b>ВО.914</b>", "Переход коаксиальный", "ADP1A-35F-35F", "TST-914", "FRX.26.901193", "1", "учтётся", "<a>Другой</a>"), ("порт 2", "<b>ВО.915</b>", "Переход коаксиальный", "ADP1A-35F-35F", "TST-915", "<span class=warn>не задан</span>", "2", "учтётся", "<a>Другой</a>")])
B = f'<div class="s"><h4>Калибровка</h4>{CAL}</div><table><tr><th>Куда</th><th>Номер</th><th>Что это</th><th>Артикул</th><th>Зав. №</th><th>ГРН</th><th>Стороной к порту</th><th>Поправка</th><th></th></tr>{T}</table>'
C = f'<div class="s"><h4><div class="seg"><span>Калибровка</span><span class="on">Замер</span></div></h4>{KB}</div>{FACTS}'
for name, body in dict(a=A, b=B, c=C).items():
    open(f"mock-{name}.html", "w", encoding="utf-8", newline="").write(page(body))
