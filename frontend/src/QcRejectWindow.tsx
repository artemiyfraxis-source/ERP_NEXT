import { useEffect, useState } from "react";
import { PageWindow } from "./PageWindow";
import { defectLabel, QcDefectPicker, type DefectRow } from "./QcDefectPicker";
import "./qcDecision.css";
import { qualityApi, type QcBatchAcceptDefect, type QcBoardGroup, type QcBoardItem, type QcDecisionDefect, type QcDisposition, type QcItemCard } from "./qualityApi";

const DISPOSITIONS: QcDisposition[] = ["Доработка", "Списание", "Использовать как есть"];
const DISPOSITION_HINTS: Record<QcDisposition, string> = {
  "Доработка": "изделие — монтажнику, после доработки снова в ОТК, все проверки заново",
  "Списание": "номер закрыт навсегда, изделие уходит из тиража КБ",
  "Использовать как есть": "изделие принято, в паспорте — «допущено решением», норма не меняется",
};

/** Брак коробки ОТК — штуками. Пояснения говорят только то, что программа делает сегодня (координатор 22.12, без
 *  обещаний): штуки брака коробки ведёт журнал (0269); «Доработка» не списание — КБ не готов, пока штуки на доработке
 *  (сдают их на доске, вкладка «Брак и доработка»); «как есть» принимает штуки новой коробкой через проверки ОТК (шаг T2). */
export const BOX_HINTS: Record<QcDisposition, string> = {
  "Доработка": "штуки возвращаются монтажнику; КБ не готов, пока они на доработке",
  "Списание": "штуки списаны и выбывают из тиража КБ",
  "Использовать как есть": "штуки принимаются новой коробкой; паспорта — после обычных проверок ОТК (класс дефекта, годный замер КСВН). Проверка не пройдёт — решение не запишется",
};
/** Брак цеха: «Доработка» открывает монтажнику «Сдать после доработки» той же операции (`hand_in_rework`). */
export const SHOP_HINTS: Record<QcDisposition, string> = {
  "Доработка": "штуки — монтажнику; после доработки он сдаёт их той же операцией («Сдать после доработки»)",
  "Списание": "штуки списаны и выбывают из тиража КБ",
  "Использовать как есть": "решение записывается; дальше по маршруту штуки оформляются отдельно",
};
const MINOR_CLASS = "Малозначительный";
/** Основание запрета «как есть» — раскрывается по нажатию под короткой причиной. */
export const USE_AS_IS_CLAUSE = "СТО ФРАК-001-2026, п. 5.3.7: «Допускается» — только малозначительный дефект, прямо указанный в разделе 4 (критический и значительный — не допускаются, п. 3.2)";
const STO_CODE = /(?<![\d.])(\d+\.\d+(?:\.\d+)+)(?![\d.])/;

/** Почему «Использовать как есть» нельзя — то же правило, что у сервера (`defect_class_refusal`, `box_use_as_is_refusal`);
 *  "" — можно или решает сервер. Изделие: каждый дефект с кодом и классом «Малозначительный». Коробка: класс берётся
 *  по коду СТО в тексте брака — кода нет, класс не определён. Брак цеха правила нет. */
export function useAsIsRefusal(group: QcBoardGroup, item?: QcBoardItem): string {
  if (item) {
    const heavy = (item.defects ?? []).filter((defect) => !defect.code || (defect.class ?? "").trim() !== MINOR_CLASS);
    if (!heavy.length) return "";
    return `Нельзя: ${heavy.slice(0, 3).map((defect) => `${defectLabel(defect)} — ${(defect.class || "класс не указан").toLocaleLowerCase("ru")}`).join("; ")}`;
  }
  // Старый ответ без отказа сервера: без кода СТО нельзя всегда, класс дефекта с кодом решит сервер.
  const rejection: (NonNullable<QcBoardGroup["rejection"]> & { use_as_is_refusal?: string }) | undefined = group.rejection;
  return rejection ? boxUseAsIsRefusal(rejection.character, rejection.description, rejection.use_as_is_refusal ?? NO_CODE) : "";
}

const NO_CODE = "Нельзя: нет кода дефекта СТО";
/** Отказ «как есть» брака коробки словами окна: `refusal` — ответ сервера, "" или ключа нет — вариант открыт. Одни слова в
 *  «Решении по браку» и в «Исправить решение». */
export function boxUseAsIsRefusal(character: string, description: string, refusal?: string): string {
  if (!refusal) return "";
  if (!STO_CODE.test(`${character} ${description}`)) return NO_CODE;
  if (refusal === NO_CODE) return "";
  // «… по Б-000001-8 нельзя: 5.8.1 … — критический. СТО ФРАК-001-2026, п. 5.3.7: …» — основание стоит ниже раскрытием.
  const reason = /нельзя: (.+?)\. СТО ФРАК/.exec(refusal)?.[1];
  return reason ? `Нельзя: ${reason}` : refusal;
}

type PlanDefectRow = { code: string; section: string; designation?: string };

/** Код типового дефекта «КСВН вне нормы»: строка плана раздела 5.8 (СТО-003; раньше 4.8.16 в СТО-001); плана нет — 5.8.1. */
export const vswrDefectCode = (defects: PlanDefectRow[]): string =>
  (defects.find((row) => row.code === "5.8.1") ?? defects.find((row) => row.section === "5.8" || row.section.startsWith("5.8."))
    ?? defects.find((row) => row.code === "4.8.16"))?.code ?? "5.8.1";

/** Обозначения СТО строк через «, »; у строк без обозначения (старый ответ) — запасное. */
export const defectStandards = (defects: PlanDefectRow[], fallback: string): string =>
  [...new Set(defects.map((row) => row.designation || fallback))].join(", ") || fallback;

/** Подпись группы разделов: «СТО ФРАК-003-2026, раздел 5.8» — когда в списке больше одного СТО, иначе «Раздел 5.8». */
export const sectionLabel = (defects: PlanDefectRow[], section: string, fallback: string): string => {
  const row = defects.find((item) => item.section === section);
  return new Set(defects.map((item) => item.designation || fallback)).size > 1 ? `${row?.designation || fallback}, раздел ${section}` : `Раздел ${section}`;
};

/** Дефект, предложенный из проверки «не годно»: код СТО (null — кода нет), место; `name` — если кода нет в плане изделия. */
export interface DefectPrefill { code: string | null; name?: string; description: string }

/** «Брак…» изделия (08.12.2026): те же дефекты, что в «Принять партию» — быстрые кнопки вида изделия, все дефекты СТО,
 *  своя причина, до 10 дефектов; у каждого обязательно «где и что именно». */
export function QcRejectWindow({ mode = "reject", serialId, number, defects, sto, prefill, busy, error, close, submit }: {
  /** «На доработку» — те же дефекты, что у брака; изделие уходит монтажнику. */
  mode?: "reject" | "rework";
  serialId: string;
  number: string;
  defects: QcItemCard["defects"];
  sto: QcItemCard["sto"];
  /** Подставлено из проверок «не годно»: дефект и место (измеренное значение); списком — по дефекту на проверку. */
  prefill?: DefectPrefill | DefectPrefill[];
  busy: boolean;
  error: string;
  close: () => void;
  submit: (defects: QcDecisionDefect[]) => void;
}) {
  // Пока список с сервера (быстрые кнопки, 4.13) не пришёл — дефекты плана карточки изделия.
  const [catalogue, setCatalogue] = useState<QcBatchAcceptDefect[]>(() => defects.map((row) => ({
    code: row.code, name: row.defect, class: row.class, action: "", decision: "reject", quick: false })));
  useEffect(() => {
    let live = true;
    try {
      qualityApi.defectCatalogue(serialId).then((value) => { if (live && value.defects.length) setCatalogue(value.defects); }).catch(() => undefined);
    } catch { /* список плана остаётся */ }
    return () => { live = false; };
  }, [serialId]);
  const [value, setValue] = useState<DefectRow[]>(() => (Array.isArray(prefill) ? prefill : prefill ? [prefill] : []).map((found) => {
    const row = defects.find((item) => item.code === found.code);
    return row ? { code: row.code, name: row.defect, cls: row.class, location: found.description }
      : { code: null, name: found.name || "КСВН выше нормы", cls: "", location: found.description };
  }));
  const ready = value.length > 0 && value.every((defect) => defect.name.trim() && defect.location.trim());
  const rework = mode === "rework";
  const heading = `${rework ? "На доработку" : "Брак"} · ${number}`;
  return <PageWindow label={heading} size="m" close={close} replace>
    <form className="panel qc-reject" onSubmit={(event) => {
      event.preventDefault();
      if (ready && !busy) submit(value.map((defect) => (defect.code
        ? { code: defect.code, location: defect.location.trim() } : { code: null, name: defect.name, location: defect.location.trim() })));
    }}>
      <div className="manual-stock-head"><h2>{heading}</h2></div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <QcDefectPicker catalogue={catalogue} value={value} onChange={(next) => setValue(next)} subject={number} listId="qcr-sto" showClass={!rework}
        title={`${rework ? "Что доработать: дефект" : "Дефект"} по ${defectStandards(defects, sto.designation)} — выберите или найдите в СТО:`} />
      <div className="form-actions">
        <button type="button" className="secondary small" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="primary small" disabled={busy || !ready}>{busy ? "Сохраняю…" : rework ? "Отправить на доработку" : "Записать брак"}</button>
      </div>
    </form>
  </PageWindow>;
}

/** Решение по браку («Ресурсное планирование»): изделия ОТК, брака цеха или брака ОТК коробки — одно окно. */
export function QcDecisionWindow({ group, item, busy, error, close, submit }: {
  group: QcBoardGroup;
  item?: QcBoardItem;
  busy: boolean;
  error: string;
  close: () => void;
  submit: (disposition: QcDisposition, act: string) => void;
}) {
  const [disposition, setDisposition] = useState<QcDisposition | "">("");
  const [act, setAct] = useState("");
  const number = item?.defect_number ?? group.defect?.number ?? group.rejection?.defect_number ?? "";
  const subject = item ? (item.factory_number || `№ ${item.position}`) : [group.task?.project, group.task?.item?.split(".").pop()].filter(Boolean).join(" · ");
  const what = item ? (item.defects?.length ? item.defects.map((defect) => `${defectLabel(defect)} — ${defect.location}`).join("; ")
    : `${item.defect_character} — ${item.defect_description}`)
    : group.defect ? `${group.defect.quantity} шт · ${group.defect.character} — ${group.defect.description}`
      : `${group.rejection?.rejected ?? 0} шт · ${group.rejection?.character ?? ""} — ${group.rejection?.description ?? ""}`;
  const refusal = useAsIsRefusal(group, item);
  const ready = Boolean(disposition && act.trim()) && !(disposition === "Использовать как есть" && refusal);
  return <PageWindow label={`Решение по браку ${number}`} size="m" close={close} replace>
    <form className="panel qc-reject" onSubmit={(event) => { event.preventDefault(); if (ready && !busy) submit(disposition as QcDisposition, act.trim()); }}>
      <div className="manual-stock-head"><h2>Решение по браку · <span className="tabular">{number}</span></h2><span className="qc-window-head">{subject}</span></div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <p className="qc-reject-what">{what}</p>
      {/* Строка «радио · название», пояснение — второй строкой под ним, при любой ширине (обход 21.12). */}
      <fieldset className="qc-dispositions qcd-options">
        <legend>Решение</legend>
        {DISPOSITIONS.map((value) => {
          const refused = value === "Использовать как есть" ? refusal : "";
          return <div key={value} className="qcd-option">
            <label className="qcd-choice">
              <input type="radio" name="disposition" value={value} checked={disposition === value} disabled={busy || Boolean(refused)} onChange={() => setDisposition(value)} />
              <b>{value}</b>
            </label>
            <small className={refused ? "tone-danger qcd-hint" : "muted qcd-hint"}>{refused || (item ? DISPOSITION_HINTS : group.defect ? SHOP_HINTS : BOX_HINTS)[value]}</small>
            {refused && <details className="qcd-why"><summary>Основание</summary>{USE_AS_IS_CLAUSE}</details>}
          </div>;
        })}
      </fieldset>
      <label>Акт / основание<input name="act" autoComplete="off" aria-label={`Акт для ${number}`} disabled={busy} value={act} onChange={(event) => setAct(event.target.value)} /></label>
      <div className="form-actions">
        <button type="button" className="secondary small" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="primary small" disabled={busy || !ready}>{busy ? "Сохраняю…" : "Принять решение"}</button>
      </div>
    </form>
  </PageWindow>;
}
