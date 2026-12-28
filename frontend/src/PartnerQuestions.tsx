import { useEffect, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { formatNumber, plural } from "./format";
import { partnerQuestionsApi, type PartnerQuestion, type PartnerQuestionRow, type PartnerQuestions as Answer } from "./partnerQuestionsApi";
import { ProjectWindow } from "./ProjectWindow";
import "./partnerQuestions.css";

/* «Партнёр изменил КБ, по которым уже работали» (28.12.2026): блок «Где сейчас» и окно сравнения. Наш состав не тронут, пока
   человек не решит. Прежний сервер этого адреса не знает (404) — блока нет, карточка работает как раньше. */

const ROWS = ["строка", "строки", "строк"] as const;
const rowsText = (count: number) => `${count} ${plural(count, ROWS)}`;
const pieces = (value: string | null) => `${formatNumber(value ?? "0")} шт`;

const differs = (pair?: { before: unknown; after: unknown }) => pair !== undefined && pair.before !== pair.after;

/** Что меняется в строках, которые есть у обоих: «количество, % брака». */
function changedFields(question: PartnerQuestion): string {
  const rows = question.rows.filter((row) => row.change === "changed");
  return [rows.some((row) => row.before !== row.after) && "количество", rows.some((row) => differs(row.scrap)) && "% брака",
    rows.some((row) => differs(row.type)) && "тип", rows.some((row) => differs(row.tolling)) && "давальческий"].filter(Boolean).join(", ");
}

/** Что сделал партнёр — одной строкой. */
export function changeText(question: PartnerQuestion): string {
  if (question.kind === "dropped") return "партнёр убрал эту КБ из своего списка";
  if (question.kind === "new") {
    return `${question.partner_index ?? "КБ"} партнёра${question.name.after ? ` «${question.name.after}»` : ""} — у нас встанет как ${question.index}`;
  }
  const count = (change: PartnerQuestionRow["change"]) => question.rows.filter((row) => row.change === change).length;
  const said = [
    question.name.before !== question.name.after && "другое название",
    count("removed") > 0 && `убрано: ${rowsText(count("removed"))}`,
    count("added") > 0 && `добавлено: ${rowsText(count("added"))}`,
    count("changed") > 0 && `изменено: ${rowsText(count("changed"))} (${changedFields(question)})`,
    question.run.before !== question.run.after && `тираж ${formatNumber(question.run.before ?? "0")} → ${formatNumber(question.run.after)}`,
  ].filter(Boolean).join(", ");
  return said || "вариант партнёра уже совпадает с нашим";
}

/** Два названия, в которых часто отличается одна цифра обозначения: различие выделено. */
export function difference(left: string, right: string): { start: string; left: string; right: string; end: string } {
  let from = 0;
  while (from < left.length && from < right.length && left[from] === right[from]) from += 1;
  let to = 0;
  while (to < left.length - from && to < right.length - from && left[left.length - 1 - to] === right[right.length - 1 - to]) to += 1;
  // Целиком число или слово: «206» против «205», а не «6» против «5».
  while (from > 0 && /[\p{L}\d]/u.test(left[from - 1]!)) from -= 1;
  while (to > 0 && /[\p{L}\d]/u.test(left[left.length - to]!)) to -= 1;
  return { start: left.slice(0, from), left: left.slice(from, left.length - to), right: right.slice(from, right.length - to), end: left.slice(left.length - to) };
}

function Names({ question }: { question: PartnerQuestion }) {
  const { before, after } = question.name;
  if (question.kind === "new") return <><dt>У партнёра</dt><dd>{after || "без названия"} · {pieces(question.run.after)}</dd></>;
  if (question.kind === "dropped") return <><dt>Сейчас у нас</dt><dd>{before} · {pieces(question.run.before)}</dd><dt>У партнёра</dt><dd>этой КБ в списке больше нет</dd></>;
  const parts = difference(before ?? "", after);
  const run = (value: string | null) => question.run.before === question.run.after ? pieces(value) : <mark>{pieces(value)}</mark>;
  const marked = (text: string) => <>{parts.start}{text && <mark>{text}</mark>}{parts.end}</>;
  return <>
    <dt>Сейчас у нас</dt><dd>{before === after ? before : marked(parts.left)} · {run(question.run.before)}</dd>
    <dt>{question.partner_index && question.partner_index !== question.index ? `У партнёра (${question.partner_index})` : "У партнёра"}</dt>
    <dd>{before === after ? after : marked(parts.right)} · {run(question.run.after)}{question.run.note && <span className="muted"> — {question.run.note}</span>}</dd>
  </>;
}

/** «0 → 3», когда меняется; у новой строки — только её значение; без перемены — пусто. */
function change(pair: { before: string | null; after: string }, words: (value: string) => string = (value) => value || "—") {
  if (pair.before === null) return words(pair.after);
  return pair.before === pair.after ? "" : <>{words(pair.before)} → <strong>{words(pair.after)}</strong></>;
}

const RESULT = { removed: "убрана", added: "", changed: "" } as const;

function Rows({ question }: { question: PartnerQuestion }) {
  if (!question.rows.length) return <p className="pq-same">Строки состава не меняются.</p>;
  // Каждое поле, которое запишет «Принять»: столбец есть, когда в нём хоть что-то меняется (новая строка меняет всё).
  const kept = question.rows.filter((row) => row.change !== "removed");
  const [scrap, type, tolling] = [kept.some((row) => differs(row.scrap)), kept.some((row) => differs(row.type)), kept.some((row) => differs(row.tolling))];
  return <table className="pw-table pq-rows">
    <thead><tr><th>Комплектующее</th><th>Ед.</th><th className="num">Сейчас на 1 шт</th><th className="num">Станет на 1 шт</th>{scrap && <th className="num">% брака</th>}{type && <th>Тип</th>}{tolling && <th>Давальческий</th>}</tr></thead>
    <tbody>{question.rows.map((row, place) => <tr key={place}>
      <td title={row.name && row.name !== row.art ? row.name : undefined}>{row.art}</td>
      <td data-label="Ед.">{row.unit}</td>
      <td className="num" data-label="Сейчас">{row.change === "added" ? "—" : formatNumber(row.before)}</td>
      <td className={`num pq-${row.change === "changed" && row.before === row.after ? "same-value" : row.change}`} data-label="Станет">{RESULT[row.change] || formatNumber(row.after)}</td>
      {scrap && <td className="num" data-label="% брака">{row.change !== "removed" && row.scrap && change(row.scrap, (value) => formatNumber(value))}</td>}
      {type && <td data-label="Тип">{row.change !== "removed" && row.type && change(row.type)}</td>}
      {tolling && <td data-label="Давальческий">{row.tolling.before === row.tolling.after ? "" : row.tolling.after ? "станет: материал заказчика" : "станет: наш материал"}</td>}
    </tr>)}</tbody>
  </table>;
}

/** Окно сравнения. Главная кнопка ничего не меняет в карточке; принять чужой состав — слева, красным, с подтверждением. */
export function PartnerQuestionWindow({ project, version, question, canEdit, close, refresh, done }: {
  project: string; version: number; question: PartnerQuestion; canEdit: boolean; close: () => void;
  refresh: () => Promise<void>; done: (text: string, warning: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  async function decide(accept: boolean) {
    if (busy) return;
    setBusy(true); setError(""); setStale(false);
    try {
      const result = await partnerQuestionsApi.decide(project, question.id, accept, version);
      const warning = result.errors.length ? `${result.index}: решение записано, но не всё пошло следом — ${result.errors.join("; ")}.` : "";
      done(accept ? `${result.index}: принят вариант партнёра.` : `${result.index}: оставлен наш вариант.`, warning);
    } catch (failure) {
      if (!live.current) return;
      setStale(failure instanceof ApiError && failure.status === 409);
      setError(failureText(failure, "Решение не записано"));
      setAsking(false); setBusy(false);
    }
  }
  const title = question.kind === "new" ? `${project}: новая КБ партнёра` : `${question.index} · ${project}: наш вариант и вариант партнёра`;
  const effect = question.kind === "new" ? `В карточку добавится ${question.index}.`
    : question.kind === "dropped" ? `Количества всех строк ${question.index} станут 0, сама КБ останется в карточке.`
    : `Название, состав и тираж ${question.index} станут как у партнёра.`;
  return <ProjectWindow title={title} label={title} size="l" busy={busy} close={close} onSubmit={() => void decide(false)}
    primary={canEdit ? { label: busy && !asking ? "Записываю…" : question.kind === "new" ? "Не добавлять" : "Оставить наш вариант" } : undefined}
    danger={canEdit ? <button type="button" className="danger" disabled={busy} onClick={() => setAsking(true)}>{question.kind === "new" ? "Добавить КБ партнёра…" : "Принять вариант партнёра…"}</button> : undefined}
    confirming={asking ? { text: `${effect} ЭТК, КД и заявки на комплектацию останутся прежними.`, verb: busy ? "Записываю…" : question.kind === "new" ? `Добавить ${question.index}` : "Принять вариант партнёра",
      run: () => void decide(true), back: () => setAsking(false) } : null}>
    <dl className="pq-names"><Names question={question} /><dt>Не применено</dt><dd>{question.why || "по КБ уже работали"}</dd></dl>
    <Rows question={question} />
    <p className="pq-same">{question.same > 0 && `Без изменений: ${rowsText(question.same)}. `}Решение действует, пока партнёр не пришлёт по этой КБ другое.{!canEdit && " Решает технолог или менеджер проекта."}</p>
    {error && <div className="error-banner" role="alert">{error}
      {stale && <> <button type="button" className="secondary small" onClick={() => void refresh()}>Обновить карточку</button></>}</div>}
  </ProjectWindow>;
}

/** Блок над таблицей КБ: вопросы, на которые ещё не ответили. Нет вопросов — нет блока. */
export function PartnerQuestions({ project, version, canEdit, refreshKey, reload, setNote, setWarning }: {
  project: string;
  /** Версия карточки на экране: сменилась — вопросы читаются заново. */
  version: number; canEdit: boolean; refreshKey: number;
  reload: () => Promise<void>; setNote: (text: string) => void; setWarning: (text: string) => void;
}) {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [failed, setFailed] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const reads = useRef(0);
  const read = async () => {
    const turn = ++reads.current;
    try {
      const next = await partnerQuestionsApi.list(project);
      if (turn === reads.current) { setAnswer(next); setFailed(""); }
    } catch (failure) {
      if (turn !== reads.current) return;
      setAnswer(null);
      setFailed(failure instanceof ApiError && failure.status === 404 ? "" : failureText(failure, "Вопросы по КБ партнёра не загружены"));
    }
  };
  useEffect(() => { void read(); return () => { reads.current += 1; }; }, [project, version, refreshKey]);
  // Другой проект — прежний ответ не его: ни блока, ни окна до нового чтения.
  const mine = answer?.project === project ? answer : null;
  const questions = mine?.questions ?? [];
  const chosen = questions.find((item) => item.id === open);
  if (failed) return <div className="error-banner" role="alert">{failed} <button type="button" className="secondary small" onClick={() => void read()}>Повторить</button></div>;
  if (!mine || !questions.length) return null;
  return <section className="pq" aria-label="Изменения партнёра">
    <header className="pq-head">
      <h2>Партнёр изменил КБ, по которым уже работали</h2>
      <span>Наш состав не тронут — нужно решение: {questions.length}</span>
    </header>
    <table><tbody>{questions.map((item) => <tr key={item.id}>
      <th scope="row">{item.kind === "new" ? "Новая" : item.index}</th>
      <td>{changeText(item)}</td>
      <td className="pq-why">{item.why}</td>
      <td><button type="button" className="secondary small" aria-haspopup="dialog" aria-label={`${canEdit ? "Сравнить и решить" : "Сравнить"}: ${item.kind === "new" ? "новая КБ партнёра" : item.index}`}
        onClick={() => setOpen(item.id)}>{canEdit ? "Сравнить и решить…" : "Сравнить…"}</button></td>
    </tr>)}</tbody></table>
    {chosen && <PartnerQuestionWindow key={chosen.id} project={project} version={mine.version} question={chosen} canEdit={canEdit}
      close={() => setOpen(null)} refresh={async () => { setOpen(null); await reload(); await read(); }}
      done={(text, warning) => { setOpen(null); setNote(text); setWarning(warning); void reload(); void read(); }} />}
  </section>;
}
