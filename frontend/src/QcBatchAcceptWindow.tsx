import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { formatMoment, plural } from "./format";
import { PageWindow } from "./PageWindow";
import { scanKey } from "./VswrSection";
import { scanText } from "./vnaScan";
import { clsTone, defectLabel, MAX_DEFECTS, QcDefectPicker, type DefectDecision as Decision, type DefectRow } from "./QcDefectPicker";
import { qualityApi, WAIT_SIZE, waitCounts, type QcBatchAcceptCard, type QcBatchAcceptItem, type QcBatchAcceptResult } from "./qualityApi";
import "./qcBatchAccept.css";

/** Дефекты каждой проверки «не годно» изделия (старый сервер шлёт только `suggest` — один и без имени). */
type Suggested = { code: string | null; name?: string; location: string };

interface Sifted { decision: Decision; defects: DefectRow[] }

/** Ключ сравнения номеров: двойники латиницы/кириллицы (scanKey) и «KB» латиницей = «КБ» (В и Б сведены к одной букве с обеих сторон). */
const numberKey = (text: string) => scanKey(text).replace(/В/g, "Б");

const lower = (text: string) => text.slice(0, 1).toLocaleLowerCase("ru") + text.slice(1);

/** «FRX.831К.КБ4.2, .3, .11 и ещё 4» — номера списком: первый полностью, следующие с тем же началом — хвостом после точки. */
export function shortNumbers(numbers: string[], limit = 6): string {
  if (!numbers.length) return "";
  const head = numbers[0];
  const prefix = head.includes(".") ? head.slice(0, head.lastIndexOf(".") + 1) : "";
  const shown = numbers.slice(0, limit).map((number, index) =>
    (index > 0 && prefix && number.startsWith(prefix) && !number.slice(prefix.length).includes(".") ? `.${number.slice(prefix.length)}` : number));
  return shown.join(", ") + (numbers.length > limit ? ` и ещё ${numbers.length - limit}` : "");
}

/** Отсев изделия, которое принять нельзя: дефекты и места предложены сервером по его проверкам. */
function suggestedSift(item: QcBatchAcceptItem, catalogue: QcBatchAcceptCard["defects"]): Sifted {
  const suggested: Suggested[] = (item as { suggestions?: Suggested[] }).suggestions ?? (item.suggest ? [item.suggest] : []);
  const known = (code: string | null) => catalogue.find((defect) => defect.code === code);
  return {
    decision: known(suggested[0]?.code ?? null)?.decision ?? "rework",
    // Код вне каталога задания не показываем голым: дефект — под своим именем или не выбран, место остаётся.
    defects: suggested.slice(0, MAX_DEFECTS).map((found) => {
      const row = known(found.code);
      return row ? { code: row.code, name: row.name, cls: row.class, location: found.location } : { code: null, name: found.name ?? "", cls: "", location: found.location };
    }),
  };
}

/** Изделие ждёт замера и остаётся в партии (владелец 28.12.2026). Старый сервер так не умеет — тогда никто не ждёт. */
const waitsIn = (card: QcBatchAcceptCard | null, item: QcBatchAcceptItem) => Boolean(card?.leaves_waiting && item.waits);

/** «Принять 12 измеренных · 5 ждут замера · доработка 1 · брак 0» — что именно сделает нажатие, в числах. «Измеренных» — только
 *  когда у каждого принимаемого свой замер: у партии по образцу и у жгута без КСВН это «шт». */
export function acceptLabel({ accept, own, waiting, rework, reject, refused = 0 }: { accept: number; own: boolean; /** «3 ждут замера» (`waitCounts`). */ waiting: string; rework: number; reject: number;
  /** Без годного замера у старого сервера: их не принять и не оставить. */ refused?: number }): string {
  const sifted = rework + reject;
  const wait = waiting ? ` · ${waiting}` : "";
  if (!accept && sifted && !refused) return `Отсеять ${sifted} шт · доработка ${rework} · брак ${reject}${wait}`;
  const what = waiting && own && accept ? plural(accept, ["измеренное", "измеренных", "измеренных"]) : "шт";
  return `Принять ${accept} ${what}${wait}${sifted ? ` · доработка ${rework} · брак ${reject}` : ""}`;
}

/** «Принять партию» (владелец 07.12.2026, 28.12.2026): измеренные изделия КБ, сданные в ОТК, принимаются одним действием, кроме
 *  отсеянных — у отсеянного дефект по СТО (или своя причина), место дефекта и решение «доработка / брак»; ждущие замера
 *  остаются в партии без решения. */
/** Код отказа «Принять партию» (409 `detail.code`): `version` — окно устарело, `rule` — отказ по правилу. */
function refusalCode(error: ApiError): string | undefined {
  const detail = error.detail;
  return detail && typeof detail === "object" ? String((detail as { code?: unknown }).code ?? "") || undefined : undefined;
}

export function QcBatchAcceptWindow({ taskId, close, onAccepted }: { taskId: string; close: () => void; onAccepted?: () => void }) {
  const [card, setCard] = useState<QcBatchAcceptCard | null>(null);
  const [loadError, setLoadError] = useState("");
  const [sifted, setSifted] = useState<Record<string, Sifted>>({});
  const [active, setActive] = useState("");
  const [scan, setScan] = useState("");
  const [scanError, setScanError] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const [result, setResult] = useState<{ value: QcBatchAcceptResult; at: string; waiting: string } | null>(null);
  const scanRef = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    setLoadError(""); setError(""); setStale(false); setCard(null);
    let live = true;
    qualityApi.getBatchAccept(taskId).then((value) => {
      if (!live) return;
      // Изделия с негодным замером отсеяны заранее: снять отсев нельзя. Ждущие замера не отсеиваются — они остаются в партии.
      const pre: Record<string, Sifted> = {};
      for (const item of value.items) if (item.blocked != null && !waitsIn(value, item)) pre[item.serial_id] = suggestedSift(item, value.defects);
      setSifted(pre); setActive(""); setCard(value);
    }).catch((reason) => { if (live) setLoadError(failureText(reason, "Партия не загрузилась")); });
    return () => { live = false; };
  }, [taskId]);
  useEffect(() => load(), [load]);
  useEffect(() => { if (card && !result) scanRef.current?.focus(); }, [card, result]);

  const items = card?.items ?? [];
  const byNumber = useMemo(() => new Map(items.map((item) => [numberKey(item.number), item])), [items]);
  const catalogue = card?.defects ?? [];

  const siftedItems = items.filter((item) => sifted[item.serial_id]);
  const rework = siftedItems.filter((item) => sifted[item.serial_id].decision === "rework").length;
  const reject = siftedItems.length - rework;
  const waitingItems = items.filter((item) => !sifted[item.serial_id] && waitsIn(card, item));
  const taken = items.filter((item) => !sifted[item.serial_id] && !waitsIn(card, item));
  const accept = taken.length;
  const activeItem = items.find((item) => item.serial_id === active && sifted[item.serial_id]);
  // Старый сервер ждущих не оставляет: без годного замера КСВН — его прежний отказ (409), окно говорит это заранее.
  const vswrRefused = taken.filter((item) => item.vswr_gap);
  // Другой замер, которого ЭТК требует от изделия, не сделан: принять можно, но контролёр видит, у кого и какого (владелец 07.12.2026).
  const unmeasured = taken.filter((item) => item.missing?.some((key) => key !== "vswr" || !item.vswr_gap));
  const missingLines = (card?.columns ?? []).map((column) => ({
    // Посреди фразы — строчными («прозвонка»), аббревиатура остаётся («КСВН»).
    title: column.title === column.title.toUpperCase() ? column.title : column.title.toLocaleLowerCase("ru"),
    numbers: unmeasured.filter((item) => item.missing.includes(column.key) && !(column.key === "vswr" && item.vswr_gap)).map((item) => item.number),
  })).filter((line) => line.numbers.length);
  const unmeasuredCount = new Set(missingLines.flatMap((line) => line.numbers)).size;
  const vswrRefusal = vswrRefused.length
    ? `Без годного замера КСВН принять нельзя: ${shortNumbers(vswrRefused.map((item) => item.number))} — измерьте или отсейте` : "";
  // Кто остаётся в партии — по словам сервера: «ждёт замера», «ждёт подтверждения замера».
  const waitText = waitCounts(waitingItems);
  const waitsSize = waitingItems.some((item) => item.waits === WAIT_SIZE);
  const waitLines = [...new Set(waitingItems.map((item) => item.waits ?? ""))].map((words) => {
    const numbers = waitingItems.filter((item) => item.waits === words).map((item) => item.number);
    return `${lower(words).replace(/^ждёт/, plural(numbers.length, ["ждёт", "ждут", "ждут"]))}: ${shortNumbers(numbers)}${words === WAIT_SIZE ? " — поставьте в карточке изделия «Годно» или «Не годно»" : ""}`;
  });
  const autoSifted = items.filter((item) => item.blocked != null && !waitsIn(card, item));

  function sift(item: QcBatchAcceptItem) {
    setSifted((prev) => (prev[item.serial_id] ? prev : { ...prev, [item.serial_id]: item.blocked != null ? suggestedSift(item, catalogue) : { decision: "rework", defects: [] } }));
    setActive(item.serial_id);
  }
  function unsift(serialId: string) {
    setSifted((prev) => { const { [serialId]: _, ...rest } = prev; return rest; });
    setActive((prev) => (prev === serialId ? "" : prev));
  }
  function submitScan() {
    const text = scan.trim();
    if (!text) return;
    // Сканер при русской раскладке набирает «АКЧю591Лю3…» — исправленный текст; набранное руками ищется как есть.
    const item = byNumber.get(numberKey(text)) ?? byNumber.get(numberKey(scanText(text)));
    if (!item) { setScanError(`Нет среди сданных в ОТК: ${text}`); }
    else { setScanError(""); sift(item); }
    setScan("");
  }
  function patch(serialId: string, change: (value: Sifted) => Sifted) {
    setSifted((prev) => (prev[serialId] ? { ...prev, [serialId]: change(prev[serialId]) } : prev));
  }
  function setLocation(serialId: string, index: number, location: string) {
    patch(serialId, (row) => ({ ...row, defects: row.defects.map((defect, at) => (at === index ? { ...defect, location } : defect)) }));
  }

  // Пока у отсеянного нет дефекта или места дефекта, кнопка недоступна — и подсказка говорит, у какого изделия.
  let hint = "";
  for (const item of siftedItems) {
    const row = sifted[item.serial_id];
    if (!row.defects.length || !row.defects[0].name) { hint = `у ${item.number} не выбран дефект`; break; }
    if (row.defects.some((defect) => !defect.location.trim())) { hint = `у ${item.number} не указано, где дефект`; break; }
  }
  // ЭТК задания не прочитана: принять нельзя ничего — только отсеять всё с дефектом (брак, доработка).
  if (!hint && card?.etk_unread && accept > 0) hint = card.etk_unread;
  // Что можно принять на самом деле: без годного КСВН не принять (одна строка-предупреждение — баннер над списком).
  const acceptable = accept - vswrRefused.length;
  const nothing = items.length > 0 && !accept && !siftedItems.length;
  const canSubmit = !!card && !busy && !stale && items.length > 0 && !nothing && !hint && !vswrRefused.length;
  // Колонки дефекта пусты, пока ничего не отсеяно — показываем их, когда есть хоть одно отсеянное (правило: пустые колонки — мусор).
  const showDefects = siftedItems.length > 0;

  async function submit() {
    if (!card || !canSubmit) return;
    setBusy(true); setError("");
    try {
      const body = siftedItems.map((item) => {
        const row = sifted[item.serial_id];
        return {
          serial_id: item.serial_id, decision: row.decision,
          defects: row.defects.map((defect) => (defect.code
            ? { code: defect.code, location: defect.location.trim() }
            : { code: null, name: defect.name, location: defect.location.trim() })),
        };
      });
      const value = await qualityApi.postBatchAccept(card.task.id, card.task.version, body, card.items.map((item) => item.serial_id),
        ...(card.leaves_waiting ? [waitingItems.map((item) => item.serial_id)] : []));
      setResult({ value, at: new Date().toISOString(), waiting: value.waiting ? waitText : "" });
      onAccepted?.();
    } catch (reason) {
      // 409 `rule` — отказ по правилу (негодное не отсеяно, нет годного замера КСВН): окно не устарело, отсев остаётся;
      // устаревшее окно — только конфликт версии (`version` или 409 без кода).
      if (reason instanceof ApiError && reason.status === 409 && refusalCode(reason) !== "rule") {
        setStale(true); setError(failureText(reason, "Задание изменилось — обновите окно"));
      } else setError(failureText(reason, "Партия не принята"));
    } finally {
      setBusy(false);
    }
  }

  const title = card ? `Принять партию · ${card.task.project} · ${card.task.kb}` : "Принять партию";
  return <PageWindow label={title} close={close} size="table" replace>
    <div className="panel qca">
      <header className="qca-head">
        <h2>{title}</h2>
        {card && <span className="qca-name" title={card.task.name}>{card.task.name}</span>}
        <span className="sp" />
        <button type="button" className="secondary qcw-x" aria-label="Закрыть" onClick={close}>×</button>
      </header>
      {loadError && <p className="error-banner qca-msg" role="alert">{loadError} <button type="button" className="secondary small" onClick={() => load()}>Обновить</button></p>}
      {!card && !loadError && <p className="empty qcp-load">Загрузка…</p>}
      {card && result && <ResultView result={result.value} at={result.at} waiting={result.waiting} close={close} />}
      {card && !result && <>
        <div className="qca-body">
          <div className={`qca-sum${card.leaves_waiting && items.some((item) => item.waits) ? " five" : ""}`}>
            <div className="qca-tile"><span className="l">Сдано в ОТК</span><b className="tabular">{items.length}</b></div>
            <div className={`qca-tile${acceptable > 0 ? " ok" : ""}`}><span className="l">Принять</span>
              <b className="tabular">{vswrRefused.length ? `${acceptable} из ${items.length}` : accept}</b></div>
            {card.leaves_waiting && items.some((item) => item.waits) && <div className={`qca-tile${waitingItems.length ? " wait" : ""}`}><span className="l">{waitsSize ? "Ждут замера или отметки" : "Ждут замера"}</span><b className="tabular">{waitingItems.length}</b></div>}
            <div className={`qca-tile${rework ? " rw" : ""}`}><span className="l">На доработку</span><b className="tabular">{rework}</b></div>
            <div className={`qca-tile${reject ? " bad" : ""}`}><span className="l">Брак</span><b className="tabular">{reject}</b></div>
            <div className="qca-tile wide"><span className="l">Контроль ОТК по ЭТК</span><span className="t">{card.control_text || "—"}</span></div>
          </div>
          <div className="qca-bar">
            <label className="qca-scan">
              <span className="visually-hidden-text">Номер изделия для отсева</span>
              <input ref={scanRef} value={scan} placeholder="Сканируйте изделие, чтобы отсеять…" autoComplete="off"
                onChange={(event) => { setScan(event.target.value); setScanError(""); }}
                onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); submitScan(); } }} />
            </label>
            <span className="muted qca-note">или галочка в списке · {waitingItems.length ? "измеренные принимаются все, кроме отсеянных" : "не отсеянные принимаются все"}
              {card.not_handed > 0 && <> · ещё не сданы цехом: <b className="tabular">{card.not_handed}</b> шт.</>}</span>
          </div>
          {scanError && <p className="error-banner qca-msg" role="alert">{scanError}</p>}
          {vswrRefusal && <p className="error-banner qca-msg" role="alert">{vswrRefusal}.</p>}
          {waitLines.length > 0 && <p className="qca-wait" role="status">Останутся в партии — {waitLines.join("; ")}. Их примете следующим разом, после {waitsSize ? (waitCounts(waitingItems.filter((item) => item.waits !== WAIT_SIZE)) ? "замера или отметки" : "отметки") : "замера"}. Коробки закроются, когда ждущих не останется.</p>}
          {(missingLines.length > 0 || autoSifted.length > 0) && <div className="qca-warn" role="status">
            {missingLines.length > 0 && <p>ЭТК требует замер изделия, замера нет у <b className="tabular">{unmeasuredCount}</b> шт.:{" "}
              {missingLines.map((line) => `${line.title} — ${shortNumbers(line.numbers)}`).join("; ")}. Принять можно — в паспорт идут только выполненные замеры.</p>}
            {autoSifted.length > 0 && <p>Отсеяно автоматически, принять нельзя: {autoSifted.map((item) => `${item.number} — ${item.blocked}`).join("; ")}.</p>}
          </div>}
          {activeItem
            ? <QcDefectPicker key={activeItem.serial_id} catalogue={catalogue} value={sifted[activeItem.serial_id].defects}
              subject={activeItem.number} title={`Дефект изделия ${activeItem.number} — выберите или найдите в СТО:`} listId="qca-sto" firstLocation={false}
              onChange={(next, decision) => patch(activeItem.serial_id, (row) => ({ decision: decision ?? row.decision, defects: next }))} />
            // Подсказка — только пока у отсеянного нет дефекта (автоотсев приходит с дефектом из замера).
            : siftedItems.some((item) => !sifted[item.serial_id].defects[0]?.name) && <p className="muted qca-note">Выберите отсеянное изделие в списке, чтобы указать дефект.</p>}
          <div className="qca-table qcp-table"><table aria-label="Изделия партии">
            <thead><tr>
              <th className="c-cb">Отсеять</th><th className="c-sn">Заводской №</th><th className="c-time">Сдано</th>
              {card.columns.map((column) => <th key={column.key} className="c-val">{column.title}</th>)}
              {showDefects && <><th>Дефект по СТО</th><th className="c-loc">Где и что именно</th><th className="c-cls">Класс</th></>}
              <th className={showDefects ? "c-dec" : undefined}>Решение</th>
            </tr></thead>
            <tbody>{items.length === 0
              ? <tr className="qcb-empty"><td colSpan={(showDefects ? 7 : 4) + card.columns.length}>В ОТК пока ничего не сдано</td></tr>
              : items.map((item) => {
                const row = sifted[item.serial_id];
                const first = row?.defects[0];
                const waits = !row && waitsIn(card, item) ? lower(item.waits ?? "") : "";
                const rest = row ? row.defects.length - 1 : 0;
                return <tr key={item.serial_id} className={[row ? (row.decision === "reject" ? "bad" : "rw") : "", active === item.serial_id && row ? "act" : ""].filter(Boolean).join(" ") || undefined}
                  tabIndex={row ? 0 : undefined} aria-label={row ? `Изделие ${item.number}` : undefined}
                  onClick={() => { if (row) { setActive(item.serial_id); } }}
                  onKeyDown={(event) => { if (row && event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); setActive(item.serial_id); } }}>
                  {/* Вся ячейка — цель нажатия (на планшете ≥ 40 px), а не 16-пиксельная галочка. */}
                  <td className="qca-cb-cell"><label className="qca-cb" onClick={(event) => event.stopPropagation()}>
                    <input type="checkbox" checked={!!row} disabled={item.blocked != null && !waitsIn(card, item)} title={item.blocked ?? undefined}
                      aria-label={`Отсеять ${item.number}`} onChange={() => (row ? unsift(item.serial_id) : sift(item))} /></label></td>
                  <td className="serial">{item.number}</td>
                  <td className="tabular">{formatMoment(item.handed_at) || "—"}</td>
                  {card.columns.map((column) => {
                    const value = item.values[column.key];
                    const due = !value && !row && item.missing?.includes(column.key);
                    const refused = due && column.key === "vswr" && item.vswr_gap;
                    return <td key={column.key} className={`tabular${value?.bad ? " tone-danger" : ""}`}>{value ? (value.bad ? <b>{value.text}</b> : value.text)
                      : due ? <span className="tone-warn" title={refused ? item.vswr_gap ?? undefined : "ЭТК требует замер этого изделия"}>нет замера</span>
                        : <span className="qcb-zero">—</span>}</td>;
                  })}
                  {showDefects && <><td className="qca-def" title={first ? defectLabel(first) : undefined}>{first ? defectLabel(first) : ""}{rest > 0 && <b className="qca-more"> +{rest}</b>}</td>
                  <td>{row && <label><span className="visually-hidden-text">{`Где и что именно: ${item.number}`}</span>
                    <input className={`qca-loc${first && first.location.trim() ? "" : " bad"}`} value={first?.location ?? ""} title={first?.location || undefined} maxLength={500} disabled={!first}
                      placeholder={first ? "где и что именно" : "сначала выберите дефект"} onClick={(event) => event.stopPropagation()}
                      onChange={(event) => setLocation(item.serial_id, 0, event.target.value)} /></label>}</td>
                  <td className={first?.cls ? `qca-cls ${clsTone(first.cls)}` : "qca-cls"}>{first?.cls || (row ? "—" : "")}</td></>}
                  <td>{row && <span className="qca-dec" role="group" aria-label={`Решение ${item.number}`}>
                    <button type="button" className={row.decision === "rework" ? "on-rw" : ""} aria-pressed={row.decision === "rework"}
                      onClick={(event) => { event.stopPropagation(); patch(item.serial_id, (value) => ({ ...value, decision: "rework" })); }}>Доработка</button>
                    <button type="button" className={row.decision === "reject" ? "on-bad" : ""} aria-pressed={row.decision === "reject"}
                      onClick={(event) => { event.stopPropagation(); patch(item.serial_id, (value) => ({ ...value, decision: "reject" })); }}>Брак</button>
                  </span>}{waits ? <span className="qcb-tag prog" title={(item.waits === WAIT_SIZE ? item.blocked : item.vswr_gap ?? item.blocked) ?? undefined}>{waits}</span> : !row && (item.vswr_gap
                    ? <span className="qcb-zero" title={item.vswr_gap}>—</span> : <span className="tone-ok">годен</span>)}</td>
                </tr>;
              })}</tbody>
          </table></div>
        </div>
        {error && <div className="error-banner qca-msg" role="alert">{error}{stale && <> <button type="button" className="secondary small" onClick={() => load()}>Обновить окно</button></>}</div>}
        {/* Одна строка действий, как во всех окнах ОТК (обход 09.12.2026): причина слева, «Отмена» и главная «Принять N шт» справа. */}
        <footer className="qca-foot">
          <span className={hint ? "tone-danger qca-note" : "muted qca-note"}>{hint || (nothing ? `принимать нечего: ${waitText}` : siftedItems.length
            ? "доработка — монтажнику в «Мои задания», после неё изделие снова в ОТК · брак — номер Б-N, решение по нему на доске ОТК, вкладка «Брак и доработка»" : "")}</span>
          <span className="sp" />
          <button type="button" className="secondary" onClick={close}>Отмена</button>
          <button type="button" className="primary" disabled={!canSubmit} onClick={() => void submit()}>
            {busy ? "Принимаю…" : acceptLabel({ accept: acceptable, own: taken.every((item) => item.values.vswr), waiting: waitText, rework, reject, refused: vswrRefused.length })}</button>
        </footer>
      </>}
    </div>
  </PageWindow>;
}

function ResultView({ result, at, waiting, close }: { result: QcBatchAcceptResult; at: string; /** «3 ждут замера»; пусто — никто не остался. */ waiting: string; close: () => void }) {
  return <>
    <div className="qca-body qca-done" role="status">
      {/* Кто-то остался ждать замера — партия принята не вся; принимать было нечего — записан только отсев. */}
      <h3>{!result.accepted ? "Отсев записан" : waiting ? "Измеренные приняты" : "Партия принята"} {formatMoment(at)}</h3>
      <p>Принято: <b className="tone-ok tabular">{result.accepted}</b> шт.
        {result.unmeasured > 0 && <span className="tone-warn"> · без замера по ЭТК: <b className="tabular">{result.unmeasured}</b> шт. — в паспорте только выполненные замеры</span>}</p>
      {waiting && <p>Остались в партии: <b className="tabular">{waiting}</b>. Коробки закроются, когда ждущих не останется</p>}
      {result.rework > 0 && <p>На доработку: <b className="tone-warn tabular">{result.rework}</b> шт. — монтажнику в «Мои задания»</p>}
      {result.rejected > 0 && <p>Брак: <b className="tone-danger tabular">{result.rejected}</b> шт.{result.defect_numbers.length > 0 && <> · {result.defect_numbers.join(", ")}</>}</p>}
      <p className="muted">{result.passport === "printed" ? "Паспорт на партию отправлен на принтер ОТК" : result.passport === "waiting" ? "Паспорт партии — после приёмки остальных" : "Паспорт на партию не печатался"}</p>
    </div>
    <footer className="qca-foot"><span className="sp" /><button type="button" className="primary" autoFocus onClick={close}>Закрыть</button></footer>
  </>;
}
