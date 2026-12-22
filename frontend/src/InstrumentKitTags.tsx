import { useEffect, useMemo, useState } from "react";
import { ApiError, type InstrumentLabelForms } from "./api";
import { formatNumber } from "./format";
import { boundPrinter, markingApi, markingProblem, sizeMatches, type MarkingCatalog, type MarkingPreview } from "./markingApi";

const TAG = { width_mm: 10, height_mm: 60 };
/** Станок самоламинирующихся бирок: профиль того же размера на другом станке — для другого носителя. */
const TAG_MACHINE = "ОБ.102";
/** Белый конец бирки — первые 15 мм; надписи буквами 1,6 мм нужна зона 13 × 8. */
const PRINTED_END = 15, TEXT = { width: 13, height: 8 }, LETTERS = 1.6, EPSILON = 1e-6;
/** Ключи отправок, ответа на которые нет: повтор после обрыва, смены вкладки или нового открытия окна вернёт ту же партию. */
const unanswered = new Map<string, string>();
const plural = (count: number) => count % 10 === 1 && count % 100 !== 11 ? "бирку"
  : count % 10 >= 2 && count % 10 <= 4 && (count % 100 < 12 || count % 100 > 14) ? "бирки" : "бирок";

/** Профиль бирки меры на ОБ.102: 10 × 60 с текстом вдоль обёртки (разметка лежит, растр повёрнут), одна зона на белом конце,
 *  буквы ровно 1,6 мм — одинаковые на всех бирках; откалиброван и привязан к принтеру. */
export function tagProfile(catalog: MarkingCatalog) {
  const machine = catalog.machines.find((item) => item.inventory_number.trim().toUpperCase() === TAG_MACHINE);
  if (!machine?.binding) return null;
  const profile = machine.profiles.find(({ calibrated, geometry }) => {
    const [zone, ...others] = geometry.zones;
    return calibrated && sizeMatches(geometry, TAG) && geometry.width_mm > geometry.height_mm && geometry.rotation === 90
      && zone && !others.length && zone.width >= TEXT.width - EPSILON && zone.height >= TEXT.height - EPSILON
      && zone.x + zone.width <= PRINTED_END + EPSILON && Math.abs(geometry.max_font_mm - LETTERS) < EPSILON && geometry.max_lines >= 3;
  });
  return profile ? { machine, profile } : null;
}

/** «Бирки мер» окна печати: бирка на каждую меру набора, печатает станок маркировки тем же путём, что «Свой текст». */
export function InstrumentKitTags({ tags, problem = "", onBusy, close }: {
  tags: InstrumentLabelForms["tags"]; problem?: string; /** Пока ответа нет, окно не меняет вкладку. */ onBusy?: (busy: boolean) => void; close: () => void;
}) {
  const [target, setTarget] = useState<ReturnType<typeof tagProfile>>(null);
  const [online, setOnline] = useState(false);
  const [preview, setPreview] = useState<MarkingPreview | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "no-profile" | "failed">("loading");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const lines = useMemo(() => tags.map((tag) => ({ text: tag.text, quantity: 1 })), [tags]);

  useEffect(() => {
    if (!lines.length) return;
    const controller = new AbortController();
    (async () => {
      const catalog = await markingApi.machines(controller.signal);
      const found = tagProfile(catalog);
      if (controller.signal.aborted) return;
      if (!found) { setState("no-profile"); return; }
      const shown = await markingApi.manualPreview({ profile_id: found.profile.id, profile_version: found.profile.version, lines, order: "listed" }, controller.signal);
      if (controller.signal.aborted) return;
      setTarget(found); setOnline(boundPrinter(catalog, found.machine)?.online ?? false); setPreview(shown); setState("ready");
    })().catch((reason) => {
      if (controller.signal.aborted) return;
      setState("failed"); setError(markingProblem(reason, "Не удалось подготовить печать бирок"));
    });
    return () => controller.abort();
  }, [lines]);

  async function print() {
    if (busy || !target || !preview || notice) return;
    const body = { profile_id: target.profile.id, profile_version: target.profile.version, lines, order: "listed" as const,
      manifest_hash: preview.manifest_hash };
    const payload = JSON.stringify(body);
    const key = unanswered.get(payload) ?? crypto.randomUUID();
    unanswered.set(payload, key);
    setBusy(true); onBusy?.(true); setError("");
    try {
      const batch = await markingApi.manualEnqueue({ ...body, idempotency_key: key });
      unanswered.delete(payload);
      setNotice(`Добавлено в очередь ${TAG_MACHINE}: ${formatNumber(batch.total)} шт.`);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status < 500) unanswered.delete(payload);   // отказ: партии нет
      setError(markingProblem(reason, "Бирки не поставлены в очередь"));
    } finally { setBusy(false); onBusy?.(false); }
  }

  if (!lines.length) return <p className="warning-inline" role="status">{problem || "Бирок нет: состав набора в карточке не указан"}</p>;
  // Предпросмотр принтера, пока его нет — растр ERP в той же разметке.
  const pictures = preview ? preview.labels.map((label) => ({ text: label.text, png_b64: label.png_b64 })) : tags;
  return <div className="kit-tags">
    <p className="muted-text">Бирка в обёртку 10 × 60 мм, станок {TAG_MACHINE}. Клеить на неподвижный корпус меры, не на гайку и не на резьбу.</p>
    <ul className="kit-tag-list">{pictures.map((tag) => <li key={tag.text}>
      <span className="kit-tag-frame"><img src={`data:image/png;base64,${tag.png_b64}`} alt={`Бирка ${tag.text.replace(/\n/g, " · ")}`} /></span>
    </li>)}</ul>
    {state === "loading" && <p className="empty" role="status">Проверка станка маркировки…</p>}
    {state === "no-profile" && <p className="warning-inline" role="status">Печатать пока нечем: у станка {TAG_MACHINE} нет откалиброванного профиля бирки меры (10 × 60 мм, поворот 90°, буквы 1,6 мм).</p>}
    {state === "ready" && !online && !notice && <p className="error-banner" role="alert">Принтер {TAG_MACHINE} не на связи</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    <div className="kit-tag-actions">
      <button type="button" className="primary small" disabled={busy || state !== "ready" || !online || !!notice} onClick={() => void print()}>
        {busy ? "Отправка…" : `Печатать ${formatNumber(lines.length)} ${plural(lines.length)}`}</button>
      <button type="button" className="secondary small" disabled={busy} onClick={close}>{notice ? "Готово" : "Отмена"}</button>
    </div>
  </div>;
}
