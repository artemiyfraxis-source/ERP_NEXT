import { useEffect, useMemo, useRef, useState } from "react";
import type { InstrumentLabelForms } from "./api";
import { formatNumber } from "./format";
import { boundPrinter, markingApi, markingProblem, sizeMatches, type MarkingCatalog, type MarkingPreview } from "./markingApi";

const TAG = { width_mm: 10, height_mm: 60 };
const plural = (count: number) => count % 10 === 1 && count % 100 !== 11 ? "бирку"
  : count % 10 >= 2 && count % 10 <= 4 && (count % 100 < 12 || count % 100 > 14) ? "бирки" : "бирок";

/** Профиль бирки меры: 10 × 60 с текстом вдоль обёртки (разметка лежит, растр повёрнут), откалиброван и привязан к принтеру. */
export function tagProfile(catalog: MarkingCatalog) {
  for (const machine of catalog.machines) {
    if (!machine.binding) continue;
    const profile = machine.profiles.find((item) => item.calibrated && sizeMatches(item.geometry, TAG)
      && item.geometry.width_mm > item.geometry.height_mm && item.geometry.rotation === 90);
    if (profile) return { machine, profile };
  }
  return null;
}

/** «Бирки мер» окна печати: бирка на каждую меру набора, печатает станок маркировки тем же путём, что «Свой текст». */
export function InstrumentKitTags({ tags, problem = "", close }: { tags: InstrumentLabelForms["tags"]; problem?: string; close: () => void }) {
  const [target, setTarget] = useState<ReturnType<typeof tagProfile>>(null);
  const [online, setOnline] = useState(false);
  const [preview, setPreview] = useState<MarkingPreview | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "no-profile" | "failed">("loading");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const key = useRef("");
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
    // Потерянный ответ: повтор с тем же ключом вернёт уже созданную партию.
    key.current ||= crypto.randomUUID();
    setBusy(true); setError("");
    try {
      const batch = await markingApi.manualEnqueue({ profile_id: target.profile.id, profile_version: target.profile.version, lines, order: "listed",
        manifest_hash: preview.manifest_hash, idempotency_key: key.current });
      setNotice(`Добавлено в очередь ${target.machine.inventory_number}: ${formatNumber(batch.total)} шт.`);
    } catch (reason) { setError(markingProblem(reason, "Бирки не поставлены в очередь")); }
    finally { setBusy(false); }
  }

  if (!lines.length) return <p className="warning-inline" role="status">{problem || "Бирок нет: состав набора в карточке не указан"}</p>;
  // Предпросмотр принтера, пока его нет — растр ERP в той же разметке.
  const pictures = preview ? preview.labels.map((label) => ({ text: label.text, png_b64: label.png_b64 })) : tags;
  return <div className="kit-tags">
    <p className="muted-text">Бирка в обёртку 10 × 60 мм, станок {target?.machine.inventory_number ?? "ОБ.102"}. Клеить на неподвижный корпус меры, не на гайку и не на резьбу.</p>
    <ul className="kit-tag-list">{pictures.map((tag) => <li key={tag.text}>
      <span className="kit-tag-frame"><img src={`data:image/png;base64,${tag.png_b64}`} alt={`Бирка ${tag.text.replace(/\n/g, " · ")}`} /></span>
    </li>)}</ul>
    {state === "loading" && <p className="empty" role="status">Проверка станка маркировки…</p>}
    {state === "no-profile" && <p className="warning-inline" role="status">Печатать пока нечем: у станка маркировки нет откалиброванного профиля 10 × 60 мм с поворотом 90°.</p>}
    {state === "ready" && !online && !notice && <p className="error-banner" role="alert">Принтер {target?.machine.inventory_number} не на связи</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    <div className="kit-tag-actions">
      <button type="button" className="primary small" disabled={busy || state !== "ready" || !online || !!notice} onClick={() => void print()}>
        {busy ? "Отправка…" : `Печатать ${formatNumber(lines.length)} ${plural(lines.length)}`}</button>
      <button type="button" className="secondary small" disabled={busy} onClick={close}>{notice ? "Готово" : "Отмена"}</button>
    </div>
  </div>;
}
