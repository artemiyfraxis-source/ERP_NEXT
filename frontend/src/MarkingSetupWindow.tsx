import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ApiError, failureText } from "./api";
import { formatNumber } from "./format";
import { MachineSetupPart } from "./MachineSetup";
import { NewProfile, PrinterClear, sourceProfiles, workplaceName } from "./MarkingProfilesWindow";
import { PageWindow } from "./PageWindow";
import { useCanPrint } from "./rights";
import { boundPrinter, formatSize, joinHalves, markingApi, splitHalves, type MarkingCatalog, type MarkingGeometry, type MarkingMachine, type MarkingProfile, type MarkingPrinter, type MarkingRect } from "./markingApi";
import {
  axisCorrection, beyondPrintable, correctionWords, expectedStart, mm1, parseMm, printableProblem, printableWidthMm, rasterUnturned, rightLimit,
  withMovedZone, withResizedZone,
} from "./markingLabelCanvas";
import "./markingSetup.css";

const TRIAL_TEXT = "АБВ 123";
const pct = (value: number, total: number) => `${Math.round((value / total) * 1e6) / 1e4}%`;
const clockNow = () => new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });

/** «откалибрована 08.12» — день подтверждения калибровки (с годом, если он не текущий). */
export function calibratedLabel(at: string | null | undefined, today = new Date()): string {
  // The server sends the journal time with its zone: the day is the operator's local one, not the UTC prefix.
  const moment = at ? new Date(at) : null;
  if (!moment || Number.isNaN(moment.getTime())) return "откалибрована";
  const two = (value: number) => String(value).padStart(2, "0");
  const year = moment.getFullYear();
  return `откалибрована ${two(moment.getDate())}.${two(moment.getMonth() + 1)}${year === today.getFullYear() ? "" : `.${year}`}`;
}

export function MarkingSetupWindow({ equipmentId, inventory, title, canEdit, canWrite, pendingSetup, close, sampleText }: {
  equipmentId: string; inventory: string; title: string; canEdit: boolean; canWrite: boolean; pendingSetup: boolean; close: () => void;
  /** The first real label text of the job at the machine, for «Пробная: …»; absent — «АБВ 123». */
  sampleText?: string;
}) {
  const [catalog, setCatalog] = useState<MarkingCatalog | null>(null);
  const [allProfiles, setAllProfiles] = useState<MarkingProfile[]>([]);
  const [profileId, setProfileId] = useState("");
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [editing, setEditing] = useState(false);
  const [target, setTarget] = useState<string | null>(null);
  const [bindBusy, setBindBusy] = useState(false);
  const load = useCallback(async (signal?: AbortSignal) => {
    const result = await markingApi.machines(signal);
    if (signal?.aborted) return;
    const own = result.machines.filter((item) => item.equipment_id === equipmentId);
    setCatalog({ ...result, machines: own });
    setAllProfiles(result.machines.flatMap((item) => item.profiles));
    setProfileId((current) => own[0]?.profiles.some((item) => item.id === current) ? current : own[0]?.profiles[0]?.id ?? "");
  }, [equipmentId]);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    load(controller.signal).catch((problem) => { if (!controller.signal.aborted) setError(failureText(problem, "Не удалось загрузить этикетки станка")); });
    return () => controller.abort();
  }, [load, reload]);
  const machine = catalog?.machines[0];
  const profile = machine?.profiles.find((item) => item.id === profileId);
  const printer = catalog ? boundPrinter(catalog, machine) : undefined;
  const online = Boolean(printer?.online && printer.present);
  const printers = catalog?.printers.filter((item) => item.kind === "gdi_png" && item.present) ?? [];
  const peel = machine?.profiles.some((item) => item.geometry.peel) ?? false;
  const locked = editing || bindBusy;
  const replaceProfile = (updated: MarkingProfile) => setCatalog((current) => current && { ...current, machines: current.machines.map((item) => ({ ...item, profiles: item.profiles.map((row) => row.id === updated.id ? updated : row) })) });

  async function bind() {
    const chosen = printers.find((item) => JSON.stringify([item.machine_id, item.name]) === target);
    if (!machine || !chosen || bindBusy) return;
    setBindBusy(true); setError("");
    try {
      const binding = await markingApi.bind(machine.equipment_id, { version: machine.binding?.version ?? 0, machine_id: chosen.machine_id, printer: chosen.name });
      setCatalog((current) => current && { ...current, machines: current.machines.map((item) => item.equipment_id === machine.equipment_id ? { ...item, binding } : item) });
      setTarget(null);
    } catch (problem) { setError(failureText(problem, "Принтер не привязан")); }
    finally { setBindBusy(false); }
  }

  const state = !machine?.binding ? { tone: "warn", text: "Принтер не привязан" } : !online ? { tone: "danger", text: "Принтер не на связи" }
    : printer?.hold ? { tone: "warn", text: "Печать на паузе" } : { tone: "ok", text: "Готов" };
  const next = !profile ? "Создайте этикетку станка" : !profile.calibrated ? "Нужна калибровка: напечатайте пробную и измерьте её линейкой"
    : "Выберите этикетку, проверьте раскладку и сделайте пробную";

  return <PageWindow label={`Наладка ${title}`} size="table" close={() => { if (!locked) close(); }}>
    <div className="panel marking-setup">
      <div className="ms-head"><h2>Наладка · {inventory} <span className="ms-model">· этикетки и принтер</span></h2>
        <button type="button" className="secondary" disabled={locked} onClick={close}>Закрыть</button></div>
      {catalog && machine && <div className="ms-status" role="status">
        <span className={`ms-state tone-${state.tone}`}><i aria-hidden="true" />{state.text}</span>
        <span className="muted">{machine.binding ? `${machine.binding.printer} ${online ? "на связи" : "не на связи"}` : "Принтер станка не выбран"}
          {printer?.hold ? ` · ${printer.hold}` : ""} · отделитель {peel ? "включён" : "выключен"} · в очереди <span className="tnum">{formatNumber(machine.binding?.pending_jobs ?? 0)}</span></span>
        <span className="ms-next">{next}</span></div>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {!catalog && !error && <div className="empty" role="status">Загрузка…</div>}
      {!catalog && error && <button type="button" className="secondary" onClick={() => setReload(reload + 1)}>Повторить загрузку</button>}
      {catalog && !machine && <div className="empty">Станок маркировки не найден — проверьте инвентарный номер {inventory}.</div>}
      {catalog && machine && <div className="ms-layout">
        <aside className="ms-side" aria-label="Этикетки станка">
          <h3>Этикетки станка</h3>
          <div className="ms-profiles">{machine.profiles.map((item) => <button key={item.id} type="button" className={`ms-prof${item.id === profileId ? " on" : ""}`}
            aria-pressed={item.id === profileId} disabled={locked && item.id !== profileId} onClick={() => setProfileId(item.id)}>
            <span className="ms-prof-title tnum">{formatSize(item.geometry)} мм</span>
            <span className={`ms-prof-sub${item.calibrated ? "" : " warn"}`}>{item.geometry.zones.length === 2 ? "флажок" : "этикетка"} · {item.calibrated ? calibratedLabel(item.calibrated_at) : "нужна калибровка"}</span>
          </button>)}
          {!machine.profiles.length && <p className="muted">Этикеток у станка ещё нет.</p>}</div>
          {canEdit && <NewProfile key={machine.equipment_id} machine={machine} sources={sourceProfiles(catalog, allProfiles)} locked={locked} buttonLabel="+ Новая этикетка…"
            onCreated={(created) => { setCatalog((current) => current && { ...current, machines: current.machines.map((item) => item.equipment_id === machine.equipment_id ? { ...item, profiles: [...item.profiles, created] } : item) }); setProfileId(created.id); }} />}
          <div className="ms-printer">
            <b>Принтер</b>
            {machine.binding ? <>
              <span>{machine.binding.printer}</span>
              <span className="muted">{printer ? workplaceName(printer) : "ПК не найден"}</span>
              <span className={online ? "tone-ok" : "tone-danger"}>{online ? "на связи" : "не на связи"}</span></>
              : <span className="tone-warn">не привязан</span>}
            {canEdit && target === null && <button type="button" className="link" disabled={locked} onClick={() => setTarget("")}>Сменить…</button>}
            {canEdit && target !== null && <div className="ms-bind">
              <label>Принтер на рабочем месте<select name="setup-printer" autoComplete="off" disabled={bindBusy} value={target} onChange={(event) => setTarget(event.target.value)}>
                <option value="">Выберите принтер…</option>{printers.map((item: MarkingPrinter) => <option key={JSON.stringify([item.machine_id, item.name])} value={JSON.stringify([item.machine_id, item.name])}>
                  {workplaceName(item)} · {item.name}{item.online ? "" : " · не на связи"}</option>)}</select></label>
              <div className="form-actions"><button type="button" className="secondary" disabled={bindBusy || !target} onClick={() => void bind()}>{bindBusy ? "Сохранение…" : "Привязать принтер"}</button>
                <button type="button" className="link" disabled={bindBusy} onClick={() => setTarget(null)}>Отмена</button></div></div>}
            {machine.binding && <PrinterClear key={`${machine.equipment_id}:${machine.binding.machine_id}:${machine.binding.printer}`} equipmentId={machine.equipment_id}
              initial={machine.binding.command ?? null} online={online} pending={machine.binding.pending_jobs ?? 0} />}
          </div>
        </aside>
        <div className="ms-main">
          {profile && <ProfileSetup key={profile.id} profile={profile} machine={machine} canEdit={canEdit} online={online} sampleText={sampleText}
            onSaved={replaceProfile} onReload={() => load()} onEditing={setEditing} />}
          {!profile && <div className="empty">Выберите или создайте этикетку.</div>}
        </div>
      </div>}
      {pendingSetup && <section className="ms-pending" aria-label="Запрос на наладку из ЭТК">
        <h3>Запрос на наладку из ЭТК</h3>
        <MachineSetupPart inventory={inventory} canWrite={canWrite} />
      </section>}
    </div>
  </PageWindow>;
}

function ProfileSetup({ profile, machine, canEdit, online, sampleText, onSaved, onReload, onEditing }: {
  profile: MarkingProfile; machine: MarkingMachine; canEdit: boolean; online: boolean; sampleText?: string;
  onSaved: (profile: MarkingProfile) => void; onReload: () => Promise<void>; onEditing: (editing: boolean) => void;
}) {
  const canPrint = useCanPrint();
  const [geometry, setGeometry] = useState(profile.geometry);
  const [name, setName] = useState(profile.name);
  const [selected, setSelected] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [calibrating, setCalibrating] = useState(false);
  const [halves, setHalves] = useState<"same" | "split">("same");
  const [text, setText] = useState(() => splitHalves(sampleText ?? "")?.[0] ?? sampleText ?? TRIAL_TEXT);
  const [right, setRight] = useState(() => splitHalves(sampleText ?? "")?.[1] ?? "123 АБВ");
  const inFlight = useRef(false);
  const flag = geometry.zones.length === 2;
  const dirty = JSON.stringify(geometry) !== JSON.stringify(profile.geometry) || name.trim().replace(/\s+/g, " ") !== profile.name;
  const rasterDirty = JSON.stringify({ ...geometry, peel: undefined }) !== JSON.stringify({ ...profile.geometry, peel: undefined });
  const sample = flag && halves === "split" ? (text.trim() && right.trim() ? joinHalves(text, right) : "") : text;
  const problem = printableProblem(geometry);
  const valid = [...Object.values(geometry).filter((value) => typeof value === "number"), ...[...geometry.zones, ...geometry.blank_zones].flatMap((zone) => Object.values(zone))]
    .every((value) => Number.isFinite(value));
  const disabled = busy || !canEdit;
  useEffect(() => { onEditing(dirty || busy); return () => onEditing(false); }, [dirty, busy, onEditing]);
  // The saved profile changed (a save, a reload after calibration): the form shows exactly what is stored.
  const synced = useRef(profile);
  useEffect(() => {
    if (synced.current === profile) return;
    synced.current = profile;
    setGeometry(profile.geometry); setName(profile.name);
  }, [profile]);
  useEffect(() => {
    if (!dirty) return;
    const prevent = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", prevent);
    return () => window.removeEventListener("beforeunload", prevent);
  }, [dirty]);

  async function act(action: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(""); setNotice("");
    try { await action(); }
    catch (reason) { setError(failureText(reason, "Действие не выполнено")); }
    finally { inFlight.current = false; setBusy(false); }
  }
  const change = (next: MarkingGeometry) => { setGeometry(next); setNotice(""); };
  const patch = (values: Partial<MarkingGeometry>) => change({ ...geometry, ...values });
  const clean = name.trim().replace(/\s+/g, " ");
  const save = () => act(async () => {
    // A rename alone keeps the calibration: the server resets it only when the raster changes.
    const keep = !rasterDirty && profile.calibrated;
    onSaved(await markingApi.profile(profile, geometry, keep, clean));
    setNotice(keep ? "Этикетка сохранена" : "Этикетка сохранена — нужна калибровка по линейке");
  });
  const trial = () => act(async () => {
    const result = await markingApi.calibration(profile, sample, true, crypto.randomUUID());
    setNotice(result.batch_id ? `Пробная «${sample}» поставлена в очередь` : "Пробная не поставлена в очередь");
  });
  const printDisabled = busy || !canPrint || !canEdit || !online || dirty || !sample.trim();
  const zone = geometry.zones[selected] ?? geometry.zones[0];
  const zoneName = (index: number) => !flag ? "Текст" : index === leftIndex(geometry) ? "Текст · левая половина" : "Текст · правая половина";

  return <div className="ms-profile" aria-label="Раскладка этикетки">
    <div className="ms-row"><h3 className="tnum">{formatSize(geometry)} мм · {flag ? "флажок" : "этикетка"}</h3>
      <span className={`ms-chip ${profile.calibrated && !rasterDirty ? "ok" : "warn"}`}>{profile.calibrated && !rasterDirty ? calibratedLabel(profile.calibrated_at) : "нужна калибровка"}</span></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <p className="success-banner" role="status">{notice}</p>}
    {problem && <p className="warning-inline" role="alert">{problem}</p>}
    <LabelCanvas geometry={geometry} selected={selected} onSelect={setSelected} onChange={change} disabled={disabled} zoneName={zoneName} sample={sample} />
    {zone && <>
      <div className="ms-zone-pick"><b>Зона «{zoneName(selected)}»</b><span className="muted">выбрана — выделена на этикетке</span></div>
      <div className="ms-fields">
        <div className="ms-f"><label htmlFor="ms-font-min">Шрифт, мм · от – до</label>
          <div className="ms-in"><input id="ms-font-min" className="num tnum" type="number" name="setup-font-min" autoComplete="off" step="0.1" min={1.6} max={10} disabled={disabled}
            value={Number.isFinite(geometry.min_font_mm) ? geometry.min_font_mm : ""} onChange={(event) => patch({ min_font_mm: event.target.valueAsNumber })} />
            <span>–</span><input className="num tnum" type="number" name="setup-font-max" autoComplete="off" step="0.1" min={1.6} max={15} disabled={disabled} aria-label="Шрифт до, мм"
              value={Number.isFinite(geometry.max_font_mm) ? geometry.max_font_mm : ""} onChange={(event) => patch({ max_font_mm: event.target.valueAsNumber })} /></div></div>
        <div className="ms-f"><label htmlFor="ms-lines">Строк не более</label>
          <input id="ms-lines" className="num tnum" type="number" name="setup-lines" autoComplete="off" min={1} max={3} step={1} disabled={disabled}
            value={Number.isFinite(geometry.max_lines) ? geometry.max_lines : ""} onChange={(event) => patch({ max_lines: event.target.valueAsNumber })} /></div>
        <div className="ms-f"><span className="ms-label" id="ms-align">Выравнивание</span>
          <div className="seg-tabs" role="group" aria-labelledby="ms-align">{([["left", "Слева"], ["center", "По центру"], ["right", "Справа"]] as const).map(([value, label]) =>
            <button key={value} type="button" className={geometry.alignment === value ? "on" : ""} aria-pressed={geometry.alignment === value} disabled={disabled}
              onClick={() => patch({ alignment: value })}>{label}</button>)}</div></div>
        {flag && <div className="ms-f"><label htmlFor="ms-halves">Текст на половинах</label>
          <select id="ms-halves" name="setup-halves" autoComplete="off" value={halves} onChange={(event) => setHalves(event.target.value as "same" | "split")}>
            <option value="same">Одинаковый на обеих</option><option value="split">Разный на левой и правой</option></select></div>}
        <div className="ms-f ms-sample"><label htmlFor="ms-sample">{flag && halves === "split" ? "Левая половина" : "Текст пробной этикетки"}</label>
          <input id="ms-sample" name="setup-sample" autoComplete="off" maxLength={480} value={text} onChange={(event) => setText(event.target.value)} /></div>
        {flag && halves === "split" && <div className="ms-f ms-sample"><label htmlFor="ms-sample-right">Правая половина</label>
          <input id="ms-sample-right" name="setup-sample-right" autoComplete="off" maxLength={480} value={right} onChange={(event) => setRight(event.target.value)} /></div>}
      </div></>}
    <details className="ms-expert"><summary>Точно в миллиметрах <span className="muted">· зоны, поворот, подача, смещения — для техника</span></summary>
      <ExpertForm geometry={geometry} name={name} onName={setName} onChange={change} disabled={disabled} /></details>
    {calibrating && <RulerCalibration profile={profile} online={online && canPrint} blocked={dirty} onSaved={onSaved} onReload={onReload} onClose={() => setCalibrating(false)} />}
    <div className="ms-actions">
      <span className="ms-sp" />
      {dirty && canEdit && <button type="button" className="secondary" disabled={busy} onClick={() => { setGeometry(profile.geometry); setName(profile.name); setError(""); }}>Отменить изменения</button>}
      {canPrint && <button type="button" className="secondary" disabled={printDisabled} onClick={() => void trial()}>
        {sample.trim() ? `Пробная: «${sample.length > 24 ? `${sample.slice(0, 23)}…` : sample}»` : "Пробная"}</button>}
      {canEdit && <button type="button" className="secondary" disabled={busy || !dirty || !valid || !clean} onClick={() => void save()}>Сохранить</button>}
      {canEdit && <button type="button" className="primary" disabled={busy || calibrating || !machine.binding} onClick={() => setCalibrating(true)}>Калибровать по линейке…</button>}
    </div>
    {dirty && <p className="muted ms-hint">Сохраните или отмените изменения перед пробной печатью, калибровкой и закрытием.</p>}
  </div>;
}

const leftIndex = (geometry: MarkingGeometry) => geometry.zones.reduce((best, zone, index) => zone.x < geometry.zones[best].x ? index : best, 0);

type Drag = { kind: "move" | "size"; index: number; x: number; y: number; start: MarkingGeometry; mmPerPx: number };

/** The label to scale: text zones (dashed), blank zones (hatched) and the strip the printer cannot reach. */
export function LabelCanvas({ geometry, selected, onSelect, onChange, disabled, zoneName, sample }: {
  geometry: MarkingGeometry; selected: number; onSelect: (index: number) => void; onChange: (geometry: MarkingGeometry) => void; disabled: boolean;
  zoneName: (index: number) => string; sample: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | null>(null);
  const { width_mm: width, height_mm: height } = geometry;
  const untouched = rasterUnturned(geometry);
  const limit = untouched ? width - printableWidthMm(geometry) : 0;
  const texts = flagTexts(geometry, sample);
  function begin(event: PointerEvent<HTMLElement>, kind: Drag["kind"], index: number) {
    onSelect(index);
    if (disabled) return;
    event.stopPropagation();
    try { event.currentTarget.setPointerCapture?.(event.pointerId); } catch { /* the pointer is already gone */ }
    const pixels = box.current?.getBoundingClientRect().width ?? 0;
    drag.current = { kind, index, x: event.clientX, y: event.clientY, start: geometry, mmPerPx: pixels > 0 ? width / pixels : 0 };
  }
  function move(event: PointerEvent<HTMLElement>) {
    const current = drag.current;
    if (!current || !current.mmPerPx) return;
    const dx = (event.clientX - current.x) * current.mmPerPx, dy = (event.clientY - current.y) * current.mmPerPx;
    const zone = current.start.zones[current.index];
    onChange(current.kind === "move" ? withMovedZone(current.start, current.index, { x: zone.x + dx, y: zone.y + dy })
      : withResizedZone(current.start, current.index, { width: zone.width + dx, height: zone.height + dy }));
  }
  function end(event: PointerEvent<HTMLElement>) {
    if (!drag.current) return;
    drag.current = null;
    try { event.currentTarget.releasePointerCapture?.(event.pointerId); } catch { /* released already */ }
  }
  function key(event: KeyboardEvent<HTMLElement>, index: number) {
    const step = event.shiftKey ? 1 : 0.1;
    const delta = ({ ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] } as Record<string, [number, number]>)[event.key];
    if (!delta || disabled) return;
    event.preventDefault();
    const zone = geometry.zones[index];
    onChange(withMovedZone(geometry, index, { x: zone.x + delta[0], y: zone.y + delta[1] }));
  }
  const place = (zone: MarkingRect) => ({ left: pct(zone.x, width), top: pct(zone.y, height), width: pct(zone.width, width), height: pct(zone.height, height) });
  return <div className="ms-canvas-wrap">
    <div ref={box} className="ms-canvas" role="group" aria-label={`Этикетка ${formatSize(geometry)} мм в масштабе`} style={{ aspectRatio: `${width} / ${height}` }}>
      {geometry.blank_zones.map((blank, index) => <div key={`b${index}`} className="ms-blank" data-testid="blank-zone" style={place(blank)}>
        <span>сгиб вокруг провода · {formatNumber(blank.width)} мм</span></div>)}
      {untouched && <div className="ms-unprintable" data-testid="unprintable" style={{ left: pct(width - limit, width), width: pct(limit, width) }}><span>не печатается</span></div>}
      {geometry.zones.map((zone, index) => <div key={`z${index}`} role="button" tabIndex={0} data-testid="text-zone" data-index={index} aria-pressed={index === selected}
        aria-label={`Зона «${zoneName(index)}»: слева ${mm1(zone.x)} мм, сверху ${mm1(zone.y)} мм, ширина ${mm1(zone.width)} мм, высота ${mm1(zone.height)} мм`}
        className={`ms-zone${index === selected ? " sel" : ""}${beyondPrintable(zone, geometry) ? " bad" : ""}${disabled ? " locked" : ""}`} style={place(zone)}
        onPointerDown={(event) => begin(event, "move", index)} onPointerMove={move} onPointerUp={end} onPointerCancel={end} onKeyDown={(event) => key(event, index)}>
        <span className="ms-tag">{zoneName(index)}</span><span className="ms-tx">{texts[index]}</span>
        {index === selected && !disabled && <i className="ms-handle" data-testid="zone-handle" aria-hidden="true"
          onPointerDown={(event) => begin(event, "size", index)} onPointerMove={move} onPointerUp={end} onPointerCancel={end} />}
      </div>)}
    </div>
    <div className="ms-dim-x"><span className="tnum">{formatNumber(width)} мм</span></div>
    <p className="ms-feed muted">{untouched
      ? `Зоны можно двигать и менять размер: шаг 0,1 мм; печатает до ${mm1(rightLimit(geometry))} мм слева направо`
      : `Поворот ${geometry.rotation}°${geometry.feed_direction === "width" ? ", подача вдоль ширины" : ""}: схема нарисована в осях этикетки, граница печати не показана — её проверяет сервер при повороте 0°`}</p>
  </div>;
}

/** What each zone shows: «ЛЕВО | ПРАВО» goes to the left and the right zone, one text — to every zone. */
function flagTexts(geometry: MarkingGeometry, sample: string): string[] {
  const parts = geometry.zones.length === 2 ? splitHalves(sample) : null;
  if (!parts) return geometry.zones.map(() => sample);
  const left = leftIndex(geometry);
  return geometry.zones.map((_, index) => index === left ? parts[0] : parts[1]);
}

/** «Слева до текста» / «Сверху до текста»: the operator enters what the ruler shows, the window does the arithmetic. */
function RulerCalibration({ profile, online, blocked, onSaved, onReload, onClose }: {
  profile: MarkingProfile; online: boolean; blocked: boolean; onSaved: (profile: MarkingProfile) => void; onReload: () => Promise<void>; onClose: () => void;
}) {
  const [printedAt, setPrintedAt] = useState("");
  const [left, setLeft] = useState("");
  const [top, setTop] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const key = useRef("");
  const inFlight = useRef(false);
  const geometry = profile.geometry;
  const expected = useMemo(() => expectedStart(geometry), [geometry]);
  const measuredX = parseMm(left), measuredY = parseMm(top);
  const x = measuredX === null ? null : axisCorrection(geometry.offset_x_mm, expected.x, measuredX);
  const y = measuredY === null ? null : axisCorrection(geometry.offset_y_mm, expected.y, measuredY);
  const ready = x !== null && y !== null && !blocked;

  async function trialPrint(target: MarkingProfile, retry = false) {
    if (!retry || !key.current) key.current = crypto.randomUUID();
    try { await markingApi.calibration(target, TRIAL_TEXT, true, key.current); key.current = ""; }
    catch (problem) {
      // A refusal (4xx) ends the request; a lost connection keeps the key so a retry cannot print twice.
      if (problem instanceof ApiError && problem.status >= 400 && problem.status < 500) key.current = "";
      throw problem;
    }
  }
  async function run(action: () => Promise<void>, fallback: string) {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(""); setNotice("");
    try { await action(); } catch (problem) { setError(failureText(problem, fallback)); }
    finally { inFlight.current = false; setBusy(false); }
  }
  const first = () => run(async () => {
    await trialPrint(profile, Boolean(key.current));
    setPrintedAt(clockNow());
  }, "Пробная не поставлена в очередь");
  const finish = () => run(async () => {
    if (!x || !y) return;
    let current = profile;
    if (x.next !== geometry.offset_x_mm || y.next !== geometry.offset_y_mm) {
      // A changed offset changes the raster, so the server drops the flag: confirm it in a second save on the new version.
      current = await markingApi.profile(current, { ...geometry, offset_x_mm: x.next, offset_y_mm: y.next }, false, current.name);
      // Each save is kept on screen at once: a failed confirmation must not leave the old version and offset here
      // (a retry would 409 or add the correction twice). The measurement belongs to the old label: measure the next one.
      onSaved(current);
      setLeft(""); setTop("");
    }
    try { current = await markingApi.profile(current, current.geometry, true, current.name, true); }
    catch (problem) {
      await onReload();
      throw new Error(`Смещение записано, калибровка не подтверждена — ${failureText(problem, "нет ответа сервера")}. Проверьте этикетку и нажмите ещё раз`);
    }
    onSaved(current);
    await onReload();
    setLeft(""); setTop("");
    const saved = `Смещение записано: по ширине ${mm1(current.geometry.offset_x_mm)} мм, по подаче ${mm1(current.geometry.offset_y_mm)} мм`;
    try { await trialPrint(current); }
    catch (problem) { setNotice(`${saved}, калибровка сохранена`); throw new Error(`Проверочная не поставлена в очередь — ${failureText(problem, "нет ответа сервера")}`); }
    setPrintedAt(clockNow());
    setNotice(`${saved}. Проверочная поставлена в очередь — измерьте её ещё раз`);
  }, "Калибровка не сохранена");

  return <section className="ms-cal" aria-label="Калибровка по линейке">
    <div className="ms-cal-head">Калибровка по пробной этикетке<span className="ms-sp" /><button type="button" className="link" disabled={busy} onClick={onClose}>Отменить калибровку</button></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <p className="success-banner" role="status">{notice}</p>}
    {blocked && <p className="warning-inline">Сначала сохраните изменения этикетки: калибровка меряет сохранённую раскладку.</p>}
    <div className="ms-steps">
      <div className={`ms-step${printedAt ? " done" : ""}`}><span className="ms-n">1</span><span className="ms-t">{printedAt ? `Пробная напечатана ${printedAt}` : "Пробная"}</span>
        <p>Одна этикетка с текстом «{TRIAL_TEXT}». Положите её на линейку.</p>
        <button type="button" className="secondary" disabled={busy || !online || blocked} onClick={() => void first()}>{printedAt ? "Напечатать ещё одну" : "Напечатать пробную"}</button>
        {!online && <p className="muted">Принтер не на связи или печать вам не открыта</p>}</div>
      <div className={`ms-step${x && y ? " done" : ""}`}><span className="ms-n">2</span><span className="ms-t">Измерьте линейкой</span>
        <p>От левого края этикетки до начала текста и от верхнего края до текста.</p>
        <div className="ms-meas">
          <label htmlFor="ms-left">Слева до текста, мм</label>
          <input id="ms-left" className="tnum" name="calibration-left" inputMode="decimal" autoComplete="off" value={left} disabled={busy} onChange={(event) => setLeft(event.target.value)} />
          <span className="muted">нужно <span className="tnum">{mm1(expected.x)}</span></span>
          <label htmlFor="ms-top">Сверху до текста, мм</label>
          <input id="ms-top" className="tnum" name="calibration-top" inputMode="decimal" autoComplete="off" value={top} disabled={busy} onChange={(event) => setTop(event.target.value)} />
          <span className="muted">нужно <span className="tnum">{mm1(expected.y)}</span></span></div>
        {(left.trim() && x === null) || (top.trim() && y === null) ? <p className="warning-inline">Введите число в миллиметрах, например 15,7</p> : null}</div>
      <div className="ms-step"><span className="ms-n">3</span><span className="ms-t">Поправка</span>
        {x && y ? <div className="ms-calc" aria-live="polite"><p>{correctionWords("ширине", x)}</p><p>{correctionWords("подаче", y)}</p></div>
          : <p className="muted">Введите оба замера — поправка посчитается сама.</p>}
        <button type="button" className="primary" disabled={busy || !ready || !online} onClick={() => void finish()}>{busy ? "Обработка…" : "Сохранить и напечатать проверочную"}</button></div>
    </div>
  </section>;
}

/** The technician's numbers: label size, turn, feed, offsets, peel-off and every zone. */
function ExpertForm({ geometry, name, onName, onChange, disabled }: {
  geometry: MarkingGeometry; name: string; onName: (name: string) => void; onChange: (geometry: MarkingGeometry) => void; disabled: boolean;
}) {
  const number = (key: "width_mm" | "height_mm" | "offset_x_mm" | "offset_y_mm", label: string, min: number, max: number) =>
    <label>{label}<input type="number" name={`expert-${key}`} autoComplete="off" inputMode="decimal" min={min} max={max} step="0.1" disabled={disabled}
      value={Number.isFinite(geometry[key]) ? geometry[key] : ""} onChange={(event) => onChange({ ...geometry, [key]: event.target.valueAsNumber })} /></label>;
  const rects = (key: "zones" | "blank_zones", label: string) => <fieldset className="ms-rects"><legend>{label}</legend>
    {geometry[key].map((zone, index) => <div className="ms-rect" key={index}><span>{key === "zones" ? "Текст" : "Пустая зона"} {index + 1}</span>
      {([["x", "Слева, мм"], ["y", "Сверху, мм"], ["width", "Ширина, мм"], ["height", "Высота, мм"]] as const).map(([field, title]) =>
        <input key={field} type="number" name={`expert-${key}-${index}-${field}`} autoComplete="off" inputMode="decimal" min={field === "x" || field === "y" ? 0 : 0.1} max={150} step="0.1"
          aria-label={`${label} ${index + 1}: ${title}`} title={title} disabled={disabled} value={Number.isFinite(zone[field]) ? zone[field] : ""}
          onChange={(event) => onChange({ ...geometry, [key]: geometry[key].map((row, at) => at === index ? { ...row, [field]: event.target.valueAsNumber } : row) })} />)}
    </div>)}{!geometry[key].length && <p className="muted">Нет</p>}</fieldset>;
  return <div className="ms-expert-body">
    <div className="ms-expert-grid">
      <label className="ms-name">Название этикетки<input name="expert-name" autoComplete="off" maxLength={80} disabled={disabled} value={name} onChange={(event) => onName(event.target.value)} /></label>
      {number("width_mm", "Ширина этикетки, мм", 5, 150)}{number("height_mm", "Высота этикетки, мм", 5, 150)}
      <label>Поворот<select name="expert-rotation" autoComplete="off" disabled={disabled} value={geometry.rotation} onChange={(event) => onChange({ ...geometry, rotation: Number(event.target.value) as MarkingGeometry["rotation"] })}>
        {[0, 90, 180, 270].map((value) => <option key={value} value={value}>{value}°</option>)}</select></label>
      <label>Подача<select name="expert-feed" autoComplete="off" disabled={disabled} value={geometry.feed_direction} onChange={(event) => onChange({ ...geometry, feed_direction: event.target.value as MarkingGeometry["feed_direction"] })}>
        <option value="height">Вдоль высоты</option><option value="width">Вдоль ширины</option></select></label>
      {number("offset_x_mm", "Смещение по ширине, мм", -5, 5)}{number("offset_y_mm", "Смещение по подаче, мм", -5, 5)}
      <label className="check-inline"><input type="checkbox" name="expert-peel" disabled={disabled} checked={Boolean(geometry.peel)} onChange={(event) => onChange({ ...geometry, peel: event.target.checked })} />Выдача по одной через отделитель</label>
    </div>
    {rects("zones", "Текстовые зоны")}{rects("blank_zones", "Зоны без печати")}
  </div>;
}
