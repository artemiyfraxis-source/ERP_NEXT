import { Fragment, useState, type ReactNode } from "react";
import { formatDay, formatNumber } from "./format";
import { REMEASURE_PRESETS, RemeasureReasonForm, type RemeasureWords } from "./RemeasureReason";
import { viewerDay } from "./serverTime";
import { VnaDeviations } from "./VnaDeviations";
import { refusalText, vnaBenchApi, type VnaBenchCheck, type VnaBenchCheckPhase, type VnaBenchDue, type VnaBenchSession, type VnaBenchState } from "./vnaBenchApi";
import { checkPieces, isCurveRun, isMeasured, piecesOut, type CheckPiece } from "./vnaBenchWorkflow";
import type { VnaBenchControl } from "./vnaControlApi";
import { REGISTRY_HREF } from "./vnaStandModel";
import "./VnaCheckWork.css";

/* Проверки ВАЦ в окне рабочего места (СТО ФРАК-002, проект изм. 3): слева — что подключить сейчас и одна кнопка, справа — ход проверки.
   Ежемесячная мерами 6650F27 (14.8): доля допуска каждого подключения; меру вне допуска, которую подключили неверно, повторяют один раз.
   Еженедельная контрольным переходом и съёмка его эталонной кривой (14.1.3, 14.3): отличие и предел. */

type Act = (key: string, operation: () => Promise<VnaBenchState>) => Promise<boolean>;

const REPEAT_WORDS: RemeasureWords = { title: "Повтор меры", label: "Причина повтора", submit: "Повторить меру", once: true,
  presets: [...REMEASURE_PRESETS.slice(0, 2), { label: "Не та мера", text: "Подключена не та мера" }] };

/** Доля допуска; у самого предела — с третьим знаком: 1,004 — уже вне его. */
export const shareText = (value: number) => formatNumber(value, { digits: Math.abs(value - 1) < 0.01 && value !== 1 ? 3 : 2, minDigits: 2 });

/** «КЗ розетка, 6650F27-DF, порт 1» переносится только после запятой: обозначение меры не рвётся по дефису. */
const Whole = ({ text }: { text: string }) => <>{text.split(/(?<=[,;]) /).map((part, index) => <Fragment key={index}>{index > 0 && " "}<span className="nowrap">{part}</span></Fragment>)}</>;

/** « Ключ: 0,9 Н·м.» — одно целое, по строкам не рвётся. */
const wrench = (phase: VnaBenchCheckPhase) => phase.torque ? ` Ключ:\u00a0${phase.torque.replace(/(\d) (?=Н)/g, "$1\u00a0")}.` : "";
/** Куда ставить и что сделать руками перед этим подключением. */
const whereTo = (phase: VnaBenchCheckPhase) => { const port = /_p([12])$/.exec(phase.key)?.[1]; return port ? `на порт ${port}` : "между портами 1 и 2"; };
export function connectHint(phase: VnaBenchCheckPhase): string {
  if ((phase.connection_no ?? 1) > 1) return `Отключите меру, поверните на 120° и подключите снова.${wrench(phase)}`;
  return `${phase.key === "thru" ? "Освободите оба порта и соедините их перемычкой" : "Освободите порт и наверните меру"}: корпус держите, крутите только гайку.${wrench(phase)}`;
}
/** То же для контрольного перехода: он всегда между портами, сторона 1 (отмечена точкой) — к порту 1. */
export function adapterHint(phase: VnaBenchCheckPhase): string {
  if ((phase.connection_no ?? 1) > 1) return `Отсоедините переход от обоих портов, поверните на 120° и подключите снова, стороной с точкой к порту 1.${wrench(phase)}`;
  return `Освободите оба порта и соедините их переходом, стороной с точкой к порту 1. Кабели не двигайте; корпус держите, крутите только гайку.${wrench(phase)}`;
}

/** Почему проверка стоит: прервали — продолжить можно с того же места, иначе — чем именно отказал ВАЦ или сервер. */
function Stopped({ check }: { check: VnaBenchCheck }) {
  if (!check.refusal) return null;
  return check.refusal.code === "stopped" ? <p className="tone-warn">Проверку прервали — её можно продолжить с этого шага.</p>
    : <div className="error-banner" role="alert">{refusalText(check.refusal)}</div>;
}

function MeasureKey({ check, session, closed, act }: { check: VnaBenchCheck; session: VnaBenchSession; closed: boolean; act: Act }) {
  return <button type="button" className="primary vna-big" disabled={closed} onClick={() => void act("check-next", () => vnaBenchApi.checkNext(session.id, check.id, check.version))}>
    {session.command || check.status === "running" ? "Выполняется…" : "Измерить"}</button>;
}

function PiecesTable({ pieces, current }: { pieces: CheckPiece[]; current: VnaBenchCheckPhase | null }) {
  /** Само подключение вне допуска; состояние третьего — вердикт всей серии. */
  const over = (phase: VnaBenchCheckPhase) => phase.share != null ? phase.share > 1 : phase.status === "failed";
  let ahead = pieces.reduce((sum, piece) => sum + piece.phases.filter(isMeasured).length, 0);
  const cell = (phase: VnaBenchCheckPhase): ReactNode => {
    if (isMeasured(phase)) return phase.share != null ? shareText(phase.share) : phase.status === "failed" ? "вне" : "да";
    ahead += 1;
    return phase.status === "running" ? "…" : ahead;
  };
  return <table className="vna-check-pieces" aria-label="Ход проверки">
    <thead><tr><th scope="col">Мера</th><th scope="col" className="where">Куда</th><th scope="col" className="num">1-е</th><th scope="col" className="num">2-е</th>
      <th scope="col" className="num">3-е</th><th scope="col" className="worst">Худшее и предел</th><th scope="col">Итог</th></tr></thead>
    <tbody>{pieces.map((piece) => {
      const measured = piece.phases.filter(isMeasured), last = measured.at(-1), out = measured.some((phase) => phase.status === "failed");
      return <tr key={`${piece.key}${piece.again ? ":again" : ""}`} className={piece.phases.includes(current as VnaBenchCheckPhase) ? "current" : ""}>
        <th scope="row"><strong>{piece.piece}</strong>{piece.again && " — повтор"} <span className="muted-text">{piece.mark}<span className="place">, {piece.place}</span></span></th>
        <td className="where">{piece.place}</td>
        {piece.phases.map((phase) => <td key={phase.connection_no} className="num" data-step={isMeasured(phase) ? undefined : phase === current ? "now" : "later"}
          aria-current={phase === current ? "step" : undefined}><span className={isMeasured(phase) && over(phase) ? "tone-danger" : undefined}>{cell(phase)}</span></td>)}
        <td className="worst num">{last?.worst?.text ?? last?.result_text ?? ""}</td>
        <td>{measured.length === piece.phases.length && <span className={out ? "tone-danger" : undefined}>{out ? "вне допуска" : "в допуске"}</span>}</td>
      </tr>;
    })}</tbody>
  </table>;
}

export function MonthlyCheck({ check, session, calibration, due, canEdit, busy, act, startAnew }: {
  check: VnaBenchCheck; session: VnaBenchSession; calibration: VnaBenchState["calibration"]; due?: VnaBenchDue; canEdit: boolean; busy: boolean;
  act: Act; startAnew: () => void;
}) {
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState("");
  const pieces = checkPieces(check.phases), out = piecesOut(pieces);
  const current = check.phases.find((phase) => !isMeasured(phase)) ?? null;
  const done = check.phases.filter(isMeasured).length;
  const closed = busy || Boolean(session.command) || !calibration.valid;   // причина — рядом: идёт команда или нет калибровки
  const failed = check.status === "failed";
  const annulled = failed && due?.status !== "failed" && Boolean(due?.annulled);
  // Калибровка кончилась — повторить нечего: после новой проверка начинается с первой меры (11.5). Аннулированной нужна новая проверка.
  const repeat = (calibration.valid && !annulled && check.can_repeat) || null, twice = (repeat?.places.length ?? 0) > 1;
  const answering = asking && repeat !== null;   // форма открыта: другие кнопки ждут ответа
  const noCalibration = !calibration.valid && <p className="tone-warn">Калибровка недействительна. Закройте это окно и откалибруйте АКМ{
    !failed && " — проверка начнётся с первой меры"}.</p>;

  const repeatKey = repeat && canEdit && (answering
    ? <RemeasureReasonForm words={REPEAT_WORDS} reason={reason} onReason={setReason} busy={busy} disabled={closed} onCancel={() => setAsking(false)}
      onSubmit={() => void act("check-repeat", () => vnaBenchApi.repeatMeasure(session.id, check.id, check.version, repeat.measure, reason.trim()))} />
    : <button type="button" className={failed ? "primary vna-big" : "secondary vna-big"} disabled={closed} onClick={() => setAsking(true)}>Повторить меру…</button>);

  const result = failed && <section className="vna-check-now" data-tone="danger" aria-label="Итог проверки">
    <h3>Проверка не пройдена</h3>
    {out.length > 0 && <p>Вне допуска: <strong><Whole text={out.join("; ")} /></strong>.</p>}
    {due?.status === "failed" && <p>Замеры этим ВАЦ остановлены.</p>}
    {annulled ? <p>Результат аннулирован: замеры разрешены, но проверку нужно провести заново.</p> : repeat ? <p>Меру подключили неверно? Повторите её: три подключения{twice && " на каждом порту"} вместо всей проверки. Один раз за проверку.</p>
      : <p>{check.repeated ? "Меру уже повторяли." : out.length > 1 ? "Повторить можно только одну меру." : ""} Почистите разъёмы, проверьте кабели и проведите проверку заново.</p>}
    {noCalibration}
    {repeatKey}
    {canEdit && !answering && <button type="button" className={repeat ? "secondary vna-big" : "primary vna-big"} disabled={closed} onClick={startAnew}>Провести проверку заново</button>}
    {!repeat && due?.status === "failed" && <p className="muted-text">Неверна сама проверка — её аннулирует суперадминистратор в карточке ВАЦ.</p>}
  </section>;

  const step = !failed && current && <section className="vna-check-now" aria-label="Что подключить">
    <div role="status">
      <p className="muted-text">{current.again ? "Повтор меры, шаг" : "Шаг"} {done + 1} из {check.phases.length}</p>
      <h3>{current.piece} {whereTo(current)}</h3>
      <p><strong>{current.mark}</strong>, подключение {current.connection_no} из {current.connections_total}</p>
      <p>{current.status === "running" ? "Идёт развёртка — не трогайте меру и кабели." : check.status === "running" ? "Читаем описания мер из прибора…" : connectHint(current)}</p>
    </div>
    {check.repeated && current.again && <p className="muted-text">Причина повтора: {check.repeated.reason}. Решает повтор.</p>}
    <Stopped check={check} />
    {noCalibration}
    {canEdit && !answering && <MeasureKey check={check} session={session} closed={closed} act={act} />}
    {repeat ? <div className="vna-check-out">
      <p><strong className="tone-danger">Вне допуска: <Whole text={repeat.label} />.</strong> Меру подключили неверно? Повторите её сейчас или в конце: три подключения{twice && " на каждом порту"}, один раз за проверку.</p>
      {repeatKey}
    </div> : out.length > 1 ? <p className="vna-check-out"><strong className="tone-danger">Вне допуска: <Whole text={out.join("; ")} />.</strong> Повторить можно только одну меру — эта проверка уже не пройдёт.</p>
      : null}
  </section>;

  return <div className="vna-check-work" role="group" aria-label="Ежемесячная проверка">
    {result || step || <section className="vna-check-now" data-tone={check.refusal ? "danger" : undefined} aria-label="Что подключить">
      {/* Мер нет: их ещё читают, карточка стенда не говорит, какую ставить, или у набора изменены названия (`kit_choice`). */}
      {check.refusal ? <><h3>Проверка остановлена</h3><div className="error-banner" role="alert">{refusalText(check.refusal)}</div></>
        : <p role="status">Читаем описания мер из прибора…</p>}
    </section>}
    {pieces.length > 0 && <div className="vna-check-table">
      <p className="muted-text">Доля допуска по подключениям, не больше 1</p>
      <PiecesTable pieces={pieces} current={failed ? null : current} />
    </div>}
  </div>;
}

const WITH_WHAT = ["Подключение 1", "Подключение 2 с первым", "Подключение 3 со средним первых двух"];

export function WeeklyCheck({ check, session, calibration, due, control, vna, canEdit, busy, act, start }: {
  check: VnaBenchCheck; session: VnaBenchSession; calibration: VnaBenchState["calibration"]; due?: VnaBenchDue; control: VnaBenchControl | null;
  vna: string; canEdit: boolean; busy: boolean; act: Act; start: (mode?: "reference") => void;
}) {
  const curve = isCurveRun(check), failed = check.status === "failed", stops = due?.status === "failed", inForce = control?.curve ?? null;
  const current = check.finished_at ? null : check.phases.find((phase) => !isMeasured(phase)) ?? null;
  const broken = check.phases.find((phase) => phase.status === "failed")?.connection_no;
  const closed = busy || Boolean(session.command) || !calibration.valid;
  const turned = check.phases.some((phase) => phase.reversed);
  // После непройденной еженедельной сервер разрешает новую кривую только с пройденными мерами: ВАЦ верен — изменился переход (14.5.3).
  const changed = stops && !turned && control?.reference_problem === "";
  /** Что делать после непройденной еженедельной, от простого к дорогому (14.5). */
  const advice = !stops && due?.annulled ? "Результат аннулирован: замеры разрешены, но проверку нужно провести заново."
    : turned ? "Похоже, переход стоит не той стороной, что при съёмке кривой. Переверните его — сторона с точкой к порту 1 — и проведите проверку заново."
    : changed ? "Меры 6650F27 в норме — значит, изменился сам переход. Снимите новую эталонную кривую: замеры пойдут, когда её утвердит суперадминистратор."
    : "Почистите разъёмы перехода и стенда, проверьте кабели и затяжку, откалибруйте АКМ заново и повторите проверку. Не пройдёт и она — проведите ежемесячную, мерами 6650F27.";
  const waiting = control?.waiting?.series === check.id ? control.waiting : null;
  const noCalibration = !calibration.valid && <p className="tone-warn">Калибровка недействительна. Закройте это окно и откалибруйте АКМ{
    current && curve && " — кривую снимают заново, с первого подключения"}.</p>;
  const anew = (label: string, mode?: "reference", main = true) => {
    const problem = (mode ? control?.reference_problem : control?.compare_problem) ?? "";
    return canEdit && <>
      <button type="button" className={`${main ? "primary" : "secondary"} vna-big`} disabled={closed || Boolean(problem)} onClick={() => start(mode)}>{label}</button>
      {problem && <p className="tone-warn">{problem}.</p>}
    </>;
  };

  const step = <section className="vna-check-now" aria-label="Что подключить">
    <div role="status">
      <p className="muted-text">{curve ? `Новая эталонная кривая, подключение ${current?.connection_no} из ${current?.connections_total}` : "Еженедельная проверка, одно подключение"}</p>
      <h3>Контрольный переход {check.number} между портами 1 и 2</h3>
      <p>{current?.status === "running" ? "Идёт развёртка — не трогайте переход и кабели." : current && adapterHint(current)}</p>
    </div>
    <Stopped check={check} />
    {noCalibration}
    {canEdit && <MeasureKey check={check} session={session} closed={closed} act={act} />}
  </section>;

  const result = <section className="vna-check-now" data-tone={failed ? "danger" : undefined} aria-label="Итог проверки">
    {curve && !failed && <>
      <h3>Кривая снята — ждёт утверждения</h3>
      <p>Утверждает суперадминистратор: карточка ВАЦ {vna}, «Контрольный переход». {inForce ? "До этого проверяют по прежней кривой." : "До этого еженедельной проверки нет."}{stops && " Замеры пойдут после утверждения."}</p>
      {waiting?.problem && <p className="tone-warn">Утвердить сейчас нельзя: {waiting.problem}.</p>}
      <p><a href={`${REGISTRY_HREF}&si=${encodeURIComponent(vna)}`} target="_blank" rel="noreferrer">Открыть карточку ВАЦ</a></p>
    </>}
    {curve && failed && <>
      <h3>Новая кривая не снята</h3>
      <p>Подключение {broken} отличается от {broken === 2 ? "первого" : "среднего первых двух"} больше погрешности ВАЦ.{inForce && " Прежняя кривая действует."}</p>
      <p>{turned ? "Похоже, одно из подключений — другой стороной: сторона с точкой всегда к порту 1. Снимите кривую заново."
        : "Почистите разъёмы перехода и стенда, проверьте затяжку и снимите кривую заново."}</p>
      {noCalibration}
      {anew("Снять заново", "reference")}
    </>}
    {!curve && <>
      <h3>Проверка не пройдена</h3>
      {stops && <p>Замеры этим ВАЦ остановлены.</p>}
      <p>{advice}</p>
      {noCalibration}
      {changed && anew("Снять новую кривую", "reference")}
      {anew("Провести проверку заново", undefined, !changed)}
      {stops && !changed && !turned && <p className="muted-text">Неверна сама проверка — её аннулирует суперадминистратор в карточке ВАЦ.</p>}
    </>}
  </section>;

  return <div className="vna-check-work" role="group" aria-label={curve ? "Съёмка эталонной кривой" : "Еженедельная проверка"}>
    {check.finished_at ? result : step}
    <div className="vna-check-table">
      <p className="muted-text">Наибольшее отличие по полосе и предел в той же точке{check.limits_note && `. ${check.limits_note}`}</p>
      <VnaDeviations label="Ход проверки" className="vna-check-pieces vna-check-deviations" rows={check.phases.map((phase, index) => ({
        name: curve ? WITH_WHAT[index] : `Переход с эталонной кривой${inForce?.measured_at ? ` от ${formatDay(viewerDay(inForce.measured_at))}` : ""}`,
        values: phase, note: curve && index === 0 && isMeasured(phase) ? "снято" : undefined, current: phase === current }))} />
    </div>
  </div>;
}
