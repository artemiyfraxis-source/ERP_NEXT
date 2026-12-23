import { useEffect, useRef, useState } from "react";
import type { VswrTracePoint } from "./api";
import { formatNumber } from "./format";

/* График КСВН стенда (вариант Б): своя шкала с подписями, норма с зоной брака и допуском на погрешность, худшая точка с её
   числом; серым и с подписью — изделия того же КБ, измеренные раньше. До замера кривой этого изделия нет, и это сказано словами. */

export interface PlotCurve { label: string; trace: VswrTracePoint[] }

const nice = (span: number, wanted: number): number => {
  const rough = span / wanted, power = 10 ** Math.floor(Math.log10(rough));
  return [1, 2, 5, 10].map((step) => step * power).find((step) => step >= rough) ?? 10 * power;
};
/** Шкала КСВН: от 1,0 до нормы с запасом или до худшей точки, что выше. */
export function plotScale(norm: number | null, slack: number, values: number[]): { top: number; step: number } {
  const worst = Math.max(1.02, ...values.filter(Number.isFinite));
  const limit = norm === null ? 1 : norm + slack;
  const top = 1 + Math.max((limit - 1) * 1.22, (worst - 1) * 1.12);
  return { top, step: nice(top - 1, 5) };
}

export function VnaPlot({ band, norm, uncertainty, curve, earlier, worst, title, empty }: {
  /** Полоса нормы, МГц. */
  band: [number, number]; norm: number | null; uncertainty: number | null;
  curve: VswrTracePoint[]; earlier: PlotCurve[];
  worst: { vswr: number; mhz: number } | null; title: string;
  /** Что сказано на месте кривой, пока её нет. */
  empty: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 900, h: 320, fs: 13 });
  useEffect(() => {
    const node = box.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const read = () => setSize({ w: Math.max(320, node.clientWidth), h: Math.max(160, node.clientHeight), fs: parseFloat(getComputedStyle(node).fontSize) || 13 });
    const observer = new ResizeObserver(read);
    observer.observe(node); read();
    return () => observer.disconnect();
  }, []);
  const { w, h, fs } = size;
  const slack = norm !== null && uncertainty ? uncertainty : 0;
  const { top, step } = plotScale(norm, slack, [...curve, ...earlier.flatMap((one) => one.trace)].map((point) => point.vswr));
  const digits = step < 0.1 ? 2 : 1;
  const [low, high] = band;
  const edge = fs * 1.6, left = fs * (2.5 + digits * 0.62), right = w - fs * 0.3, x0 = left + edge, x1 = right - edge, y0 = h - fs * 3.6, y1 = fs * 0.8;
  const x = (mhz: number) => x0 + (Math.min(high, Math.max(low, mhz)) - low) / (high - low || 1) * (x1 - x0);
  const y = (value: number) => y0 - (Math.min(top, Math.max(1, value)) - 1) / (top - 1) * (y0 - y1);
  const path = (trace: VswrTracePoint[]) => trace.map((point, index) => `${index ? "L" : "M"}${x(point.mhz).toFixed(1)} ${y(point.vswr).toFixed(1)}`).join("");
  const ticksY = Array.from({ length: Math.floor((top - 1) / step + 1e-6) + 1 }, (_, index) => 1 + index * step);
  const stepX = nice(high - low, w < 700 ? 5 : 9);
  const ticksX = [low, ...Array.from({ length: Math.floor(high / stepX) }, (_, index) => (index + 1) * stepX).filter((mhz) => mhz > low + stepX * 0.35 && mhz < high - stepX * 0.35), high];
  const small = Array.from({ length: Math.ceil(high / stepX) + 1 }, (_, index) => (index + 0.5) * stepX).filter((mhz) => mhz > low && mhz < high);
  const label = "полоса нормы, МГц", yb = y0 + fs * 2.9, gap = label.length * fs * 0.26 + fs * 0.7;
  const mark = worst ? { x: x(worst.mhz), y: y(worst.vswr), up: y(worst.vswr + slack), down: y(worst.vswr - slack) } : null, cap = fs * 0.46;
  const markText = worst ? `${formatNumber(worst.vswr, { digits: 3, minDigits: 2 })} на ${formatNumber(worst.mhz, { digits: 0 })} МГц` : "";
  const half = markText.length * fs * 0.42;
  return <section className="vb-chart" aria-label="График КСВН">
    <div className="vb-legend"><b>{title}</b>
      {curve.length > 0 && <span><i className="now" />этот замер</span>}
      {earlier.length > 0 && <span><i />{earlier.map((one) => one.label).join(" и ")}, измерен{earlier.length > 1 ? "ы" : "о"} раньше</span>}
      {slack > 0 && <span><i className="slack" />допуск на погрешность</span>}</div>
    <div ref={box} className="vb-plot">
      <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label={`${title}${markText ? `: худшее ${markText}` : ""}${norm !== null ? `, норма ${formatNumber(norm, { digits: 3, minDigits: 2 })}` : ""}`}>
        <defs><pattern id="vb-slack" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="7" /></pattern></defs>
        <rect className="out" x={left} y={y1} width={edge} height={y0 - y1} /><rect className="out" x={x1} y={y1} width={edge} height={y0 - y1} />
        {norm !== null && <><rect className="no" x={x0} y={y1} width={x1 - x0} height={Math.max(0, y(norm + slack) - y1)} />
          {slack > 0 && <rect className="slack" x={x0} y={y(norm + slack)} width={x1 - x0} height={y(norm) - y(norm + slack)} />}</>}
        {ticksY.map((value) => <g key={value}>{value > 1 && <line className="grid" x1={left} x2={right} y1={y(value)} y2={y(value)} />}
          <text x={left - fs * 0.6} y={y(value) + fs * 0.35} textAnchor="end">{formatNumber(value, { digits, minDigits: digits })}</text></g>)}
        {small.map((mhz) => <line key={mhz} className="tick" x1={x(mhz)} x2={x(mhz)} y1={y0} y2={y0 + fs * 0.28} />)}
        {ticksX.map((mhz, index) => <g key={mhz}>{index > 0 && index < ticksX.length - 1 && <line className="grid" x1={x(mhz)} x2={x(mhz)} y1={y1} y2={y0} />}<line className="tick" x1={x(mhz)} x2={x(mhz)} y1={y0} y2={y0 + fs * 0.5} />
          <text x={x(mhz)} y={y0 + fs * 1.7} textAnchor="middle">{formatNumber(mhz, { digits: 0 })}</text></g>)}
        <path className="tick" d={`M${x0} ${yb - 4}v8M${x0} ${yb}H${(x0 + x1) / 2 - gap}M${(x0 + x1) / 2 + gap} ${yb}H${x1}M${x1} ${yb - 4}v8`} />
        <text className="quiet" x={(x0 + x1) / 2} y={yb + fs * 0.35} textAnchor="middle">{label}</text>
        {earlier.map((one) => <path key={one.label} className="mem" d={path(one.trace)} />)}
        {curve.length > 0 && <path className="now" d={path(curve)} />}
        <path className="axis" d={`M${left} ${y1}V${y0}H${right}`} />
        {norm !== null && <><line className="limit" x1={x0} x2={x1} y1={y(norm)} y2={y(norm)} />
          <text className="bad" x={x1 - fs * 0.5} y={y(norm) + fs * 1.35} textAnchor="end">норма {formatNumber(norm, { digits: 3, minDigits: 2 })}</text>
          <text className="over" x={x0 + fs * 0.6} y={y1 + fs * 1.5}>брак</text></>}
        {mark && <><path className="hair" d={`M${left} ${mark.y}H${mark.x}V${y0}`} />{slack > 0 && <path className="whisker" d={`M${mark.x} ${mark.up}V${mark.down}M${mark.x - cap} ${mark.up}h${2 * cap}M${mark.x - cap} ${mark.down}h${2 * cap}`} />}<circle className="mark" cx={mark.x} cy={mark.y} r={fs * 0.45} />
          {mark.y > y1 + fs * 2.6 ? <text className="worst" x={Math.min(x1 - half, Math.max(x0 + half, mark.x))} y={mark.up - fs * 0.8} textAnchor="middle">{markText}</text>
            // Точка у верхнего края: число сбоку от пика, а не поверх кривой.
            : <text className="worst" x={mark.x + (mark.x + half * 2.4 < x1 ? fs * 1.6 : -fs * 1.6)} y={mark.y + fs * 0.4} textAnchor={mark.x + half * 2.4 < x1 ? "start" : "end"}>{markText}</text>}</>}
        {!curve.length && empty && <text className="empty" x={(x0 + x1) / 2} y={norm === null ? (y0 + y1) / 2 : y(norm) + fs * 2.6} textAnchor="middle">{empty}</text>}
      </svg>
    </div>
  </section>;
}
