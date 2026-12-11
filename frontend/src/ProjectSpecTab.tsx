import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  kitsetsApi,
  type KitsetAssembly,
  type KitsetCard,
  type KitsetComponent,
  type KitsetIssueAssembly,
  type KitsetLot,
  type KitsetReserve,
} from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { useLatestSearch } from "./useLatestSearch";
import { message } from "./projectsShared";
import { ProjectWindow } from "./ProjectWindow";
import { formatServerClock } from "./serverTime";
import { ExcludedMark, exclusionText } from "./ProjectSostavTab";

/** «Выдаём вровень» (владелец, 10.10.2026): запас на брак пока не добавляется — как `SCRAP_APPLIED` на сервере. */
export const KIT_SCRAP_APPLIED = false;

/** Mirror of the server `KitComponent.batch`: расход × тираж (× (1 + брак/100), когда запас включён), до сотых;
 *  штучное — затем вверх до целого (половинки штуки не бывает, Василий 04.10), метры до сотых — «На партию» при вводе. */
export function kitBatch(per: string, run: string, scrap: string, unit: string) {
  const num = (value: string) => {
    const parsed = parseFloat(String(value ?? "").replace(/\s/g, "").replace(",", "."));
    return Number.isFinite(parsed) ? parsed : 0;
  };
  const allowance = KIT_SCRAP_APPLIED ? num(scrap) / 100 : 0;
  const batch = Math.round(num(per) * num(run) * (1 + allowance) * 100) / 100;
  return unit === "шт" ? Math.ceil(batch) : batch;
}

/** Ячейка «ГРН склада»: выбранный ГРН и сколько из «на партию» уже в резерве под КБ. Выбран ГРН, а резерва нет
 *  (единицы партии и позиции не сходятся) — «резерв при комплектации». ГРН не выбран — пусто. */
export function lotLabel(lot: KitsetLot | null, reserve: KitsetReserve | null | undefined, batch: number) {
  if (!lot?.grn) return "";
  const grn = `${lot.grn}${lot.package ? ` / ${lot.package}` : ""}`;
  return reserve && reserve.grn === lot.grn
    ? `${grn} · резерв ${reserve.quantity} из ${batch}`
    : `${grn} · резерв при комплектации`;
}

const STALE_LOT_TEXT = "Партия изменилась — обновите список ГРН";

type Draft = { per: string; scrap: string; name: string; link: string; lot: KitsetLot | null };

type SpecRow = { assembly: KitsetAssembly; component: KitsetComponent };

export function SpecTab({ card, canEdit, setNote, setWarning, reload }: {
  card: KitsetCard; canEdit: boolean; setNote: (text: string) => void; setWarning: (text: string) => void; reload: () => Promise<void>;
}) {
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [autosave, setAutosave] = useState("правки сохраняются сами");
  const [picking, setPicking] = useState<{ assembly: KitsetAssembly; component: KitsetComponent } | null>(null);
  const [issuing, setIssuing] = useState(false);
  const key = (index: string, art: string) => `${index}\u0000${art}`;
  const draftOf = (assembly: KitsetAssembly, component: KitsetComponent): Draft =>
    drafts[key(assembly.index, component.art)] || { per: component.per, scrap: component.scrap, name: component.name, link: component.link, lot: component.lot };

  function edit(assembly: KitsetAssembly, component: KitsetComponent, patch: Partial<Draft>) {
    setDrafts((current) => ({ ...current, [key(assembly.index, component.art)]: { ...draftOf(assembly, component), ...patch } }));
  }

  /* Автосохранение ОДНОЙ строки (владелец 02.09.2026): правка одной ячейки не перезаписывает соседние двадцать. */
  async function save(assembly: KitsetAssembly, component: KitsetComponent, patch: Partial<Draft> = {}): Promise<string> {
    const draft = { ...draftOf(assembly, component), ...patch };
    setAutosave("сохраняю…");
    try {
      await kitsetsApi.saveLines(card.project, [{
        index: assembly.index, art: component.art, per: draft.per, scrap: draft.scrap,
        name: draft.name, link: draft.link, lot: draft.lot,
      }]);
      setAutosave(`сохранено ${formatServerClock(new Date())}`);
      if (patch.lot !== undefined) await reload();  // резерв под выбранный ГРН уже стоит: ячейка покажет его
      return "";
    } catch (reason) {
      // 409: партию успели изменить с момента, когда список ГРН был загружен — выбор не принят.
      const text = reason instanceof ApiError && reason.status === 409 ? STALE_LOT_TEXT : message(reason, "ошибка");
      setAutosave(`не сохранено: ${text}`);
      return text;
    }
  }

  /** Выбор ГРН: пока сохранение не прошло, выбор в строке не остаётся; пустая строка — принято. */
  async function pickLot(row: SpecRow, lot: KitsetLot | null): Promise<string> {
    const before = draftOf(row.assembly, row.component).lot;
    edit(row.assembly, row.component, { lot });
    const failure = await save(row.assembly, row.component, { lot });
    if (failure) edit(row.assembly, row.component, { lot: before });
    return failure;
  }

  // Снятая с заказа КБ — только на чтение: ни правок строк, ни выбора ГРН.
  const editable = (assembly: KitsetAssembly) => canEdit && !assembly.excluded;
  const specRows: SpecRow[] = card.assemblies.flatMap((assembly) => assembly.components.map((component) => ({ assembly, component })));
  const specColumns: DataColumn<SpecRow>[] = [
    { key: "art", title: "Артикул КД", width: 170, wrap: true, value: ({ component }) => component.art },
    { key: "type", title: "Тип", width: 90, filter: true, value: ({ component }) => component.type },
    { key: "name", title: "Наименование", value: ({ assembly, component }) => draftOf(assembly, component).name,
      render: ({ assembly, component }) => <input aria-label={`Наименование ${component.art}`} value={draftOf(assembly, component).name} disabled={!editable(assembly)} onChange={(event) => edit(assembly, component, { name: event.target.value })} onBlur={() => void save(assembly, component)} /> },
    { key: "link", title: "Ссылка", width: 180, value: ({ assembly, component }) => draftOf(assembly, component).link, render: ({ assembly, component }) => {
      const link = draftOf(assembly, component).link;
      return <div className="kit-link">
        <input aria-label={`Ссылка ${component.art}`} value={link} placeholder="—" disabled={!editable(assembly)} onChange={(event) => edit(assembly, component, { link: event.target.value })} onBlur={() => void save(assembly, component)} />
        {/^https?:\/\//i.test(link) && <a href={link} target="_blank" rel="noopener" title="Открыть">↗</a>}
      </div>;
    } },
    { key: "per", title: "На 1 шт", width: 72, numeric: true, value: ({ assembly, component }) => draftOf(assembly, component).per,
      render: ({ assembly, component }) => <input aria-label={`На 1 шт ${component.art}`} value={draftOf(assembly, component).per} disabled={!editable(assembly)} onChange={(event) => edit(assembly, component, { per: event.target.value })} onBlur={() => void save(assembly, component)} /> },
    { key: "scrap", title: "% брака", width: 72, numeric: true, value: ({ assembly, component }) => draftOf(assembly, component).scrap,
      render: ({ assembly, component }) => <input aria-label={`% брака ${component.art}`} value={draftOf(assembly, component).scrap} disabled={!editable(assembly)} onChange={(event) => edit(assembly, component, { scrap: event.target.value })} onBlur={() => void save(assembly, component)} /> },
    { key: "batch", title: "На партию", width: 84, numeric: true, value: ({ assembly, component }) => {
      const draft = draftOf(assembly, component);
      return kitBatch(draft.per, assembly.run, draft.scrap, component.unit);
    } },
    { key: "unit", title: "Ед.", width: 44, value: ({ component }) => component.unit },
    { key: "lot", title: "ГРН склада", width: 300, value: ({ assembly, component }) => lotLabel(
      draftOf(assembly, component).lot, component.reserve, kitBatch(draftOf(assembly, component).per, assembly.run, draftOf(assembly, component).scrap, component.unit),
    ), render: ({ assembly, component }) => {
      const draft = draftOf(assembly, component);
      const text = lotLabel(draft.lot, component.reserve, kitBatch(draft.per, assembly.run, draft.scrap, component.unit));
      return <button className="secondary small" disabled={!editable(assembly)} onClick={() => setPicking({ assembly, component })}>
        {text || "выбрать со склада"}
      </button>;
    } },
  ];

  return <div className="kit-pane">
    <p className="page-sub">«ГРН склада» резервируется сразу при выборе; без ГРН позиция ждёт поставки. Правки сохраняются сами.{KIT_SCRAP_APPLIED ? "" : " Выдаём вровень: «% брака» пока не добавляется к «На партию», нехватку довыдают."}</p>
    {canEdit
      ? <div className="page-actions"><button className="secondary" onClick={() => setIssuing(true)}>Отправить на комплектацию…</button><span className="muted kit-autosave">{autosave}</span></div>
      : <p className="page-sub">Раздел открыт на просмотр — править и отправлять нельзя.</p>}
    {issuing && <IssueKitWindow project={card.project} deadline={card.deadline} close={() => setIssuing(false)} done={(text, reserveError) => {
      setIssuing(false); setNote(text);
      setWarning(reserveError ? `Резерв ГРН пересчитан не полностью: ${reserveError}` : "");
      void reload();
    }} />}
    {picking && <LotPicker project={card.project} component={picking.component} batch={kitBatch(draftOf(picking.assembly, picking.component).per, picking.assembly.run, draftOf(picking.assembly, picking.component).scrap, picking.component.unit)}
      current={draftOf(picking.assembly, picking.component).lot}
      close={() => setPicking(null)}
      pick={async (lot) => {
        const failure = await pickLot(picking, lot);
        if (!failure) setPicking(null);
        return failure;
      }} />}
    {card.assemblies.map((assembly) => <div key={assembly.index} className={assembly.excluded ? "kit-spec kb-off" : "kit-spec"}>
      {assembly.excluded
        ? <>
          <p><strong className="kb-off-name">{assembly.index}</strong> <span className="kb-off-name">{assembly.name}</span> <span className="muted">кол-во {assembly.run}</span> <ExcludedMark index={assembly.index} excluded={assembly.excluded} /></p>
          <p className="kb-off-note">Снята с заказа: {exclusionText(assembly.excluded)}. На комплектацию не отправляется, строки только для просмотра.</p>
        </>
        : <p><strong>{assembly.index}</strong> {assembly.name} <span className="muted">кол-во {assembly.run}</span></p>}
      <DataTable
        rows={specRows.filter((row) => row.assembly.index === assembly.index)}
        columns={specColumns}
        rowKey={({ component }) => key(assembly.index, component.art)}
        storageKey="kit-spec"
        label={`Спецификация ${assembly.index}`}
        exportName={`Спецификация ${card.project} ${assembly.index}`}
        emptyText="В сборке нет позиций."
      />
    </div>)}
  </div>;
}

export function LotPicker({ project, component, batch, current, close, pick }: {
  project: string; component: KitsetComponent; batch: number; current: KitsetLot | null; close: () => void; pick: (lot: KitsetLot | null) => Promise<string>;
}) {
  // Склад ищет по всем словам сразу: партия, принятая под другим названием, находится по артикулу — начинаем с него.
  const first = component.art || component.name;
  const [query, setQuery] = useState(first);
  const [unbinding, setUnbinding] = useState(false);
  const [pickError, setError] = useState("");
  const [stamp, setStamp] = useState(0);
  const [busy, setBusy] = useState(false);
  const search = useRef<HTMLInputElement>(null);
  // Окно само берёт фокус при открытии (PageWindow) — после него фокус на поиск, чтобы можно было сразу печатать.
  useEffect(() => { const timer = window.setTimeout(() => search.current?.focus(), 0); return () => window.clearTimeout(timer); }, []);
  // Only the answer to the current query/project is shown; «Выбрать» waits while the list belongs to an older one.
  const found = useLatestSearch(async () => {
    const lots = (await kitsetsApi.lots(query, project)).lots;
    // По артикулу пусто, а название есть — один раз ищем по названию и говорим об этом.
    if (!lots.length && query === first && component.art && component.name && component.name !== component.art) {
      const byName = (await kitsetsApi.lots(component.name, project)).lots;
      return { lots: byName, note: byName.length ? `по артикулу ${component.art} не найдено — показано по названию` : "" };
    }
    return { lots, note: "" };
  }, [query, project, stamp], { fallback: "Склад не ответил" });
  const lots = found.data?.lots ?? null;
  const note = found.data?.note ?? "";
  const error = pickError || found.error;
  /* Отказ сохранения (партия изменилась): окно остаётся, текст отказа сверху, список ГРН перечитывается. */
  async function choose(lot: KitsetLot | null) {
    if (busy) return;
    setBusy(true); setError("");
    const failure = await pick(lot);
    if (failure) { setError(failure); setUnbinding(false); setStamp((value) => value + 1); setBusy(false); }
  }
  const unbind = current ? <button type="button" className="danger" disabled={busy} onClick={() => setUnbinding(true)}>Снять привязку</button> : undefined;
  return <ProjectWindow title={`ГРН для «${component.name || component.art}»`} label="Выбор ГРН" size="table" busy={busy} close={close}
    onSubmit={() => undefined} danger={unbind}
    confirming={unbinding ? { text: "ГРН перестанет быть зарезервирован под позицию.", verb: "Снять привязку", run: () => void choose(null), back: () => setUnbinding(false) } : null}>
    <p className="page-sub">Нужно на партию: {batch}. Выбранный ГРН резервируется сразу при выборе.</p>
    <input aria-label="Поиск по складу" autoFocus ref={search} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="наименование, артикул, ГРН" />
    {error && <div className="error-banner" role="alert">{error}</div>}
    {note && !found.loading && <p className="muted" role="status">{note}</p>}
    <div className="table-wrap"><table className="lot-table">
      <thead><tr><th>Склад</th><th>ГРН</th><th>Пакет</th><th>Наименование</th><th>Место</th><th>Доступно</th><th /></tr></thead>
      <tbody>{(lots || []).map((lot) => <tr key={lot.lot_id} className={current?.grn === lot.grn && (current?.package || "") === lot.package ? "selected" : ""}>
        <td className="lot-wh">{lot.warehouse}</td><td className="lot-grn">{lot.grn}</td><td className="lot-pkg">{lot.package}</td><td className="lot-name">{lot.name}</td><td className="lot-loc">{lot.storage_location}</td>
        <td className="num lot-avail">{lot.available} {lot.unit}{lot.reserved && <div className="muted">из них резерв проекта {lot.reserved} {lot.unit}</div>}</td>
        <td className="lot-act"><button type="button" className="secondary small" disabled={busy || found.loading} onClick={() => void choose({ lot_id: lot.lot_id, warehouse: lot.warehouse, grn: lot.grn, package: lot.package, version: lot.version })}>Выбрать</button></td>
      </tr>)}</tbody>
    </table></div>
    {found.loading && <div className="empty" role="status">Ищу…</div>}
    {lots && !found.loading && !lots.length && <div className="empty">Ничего не нашлось — сократите запрос или ищите по артикулу.</div>}
  </ProjectWindow>;
}

/* «Отправить на комплектацию» уходит по одной заявке на КБ; КБ с живой заявкой (не «Отменена») второй раз не уходит
   (прод 180К.11, 10.10.2026: двойное нажатие задвоило КБ1 и её резерв) — окно показывает их с номером заявки.
   Окно по стандарту 09.12.2026 (Esc, ×, строка действий внизу); срок по умолчанию — дедлайн проекта, если он ещё впереди
   (PJ-SPEC PRJ-16), раньше сегодняшнего не ставится. Открывается главной кнопкой карточки и со вкладки «Спецификация». */
export function IssueKitWindow({ project, deadline: projectDeadline, close, done }: {
  project: string; deadline?: string | null; close: () => void; done: (text: string, reserveError: string) => void;
}) {
  const today = localDay(new Date());
  const [deadline, setDeadline] = useState(projectDeadline && projectDeadline >= today ? projectDeadline : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [kbs, setKbs] = useState<KitsetIssueAssembly[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [ticked, setTicked] = useState<string[]>([]);
  useEffect(() => {
    let live = true;
    kitsetsApi.issueState(project)
      .then((result) => {
        if (!live) return;
        if (!Array.isArray(result.assemblies)) { setLoadFailed(true); return; }
        setKbs(result.assemblies);
        // Молча ничего не отмечается (прод 663К.3, 09.12.2026) — кроме единственной КБ, которую вообще можно отправить.
        const sendable = result.assemblies.filter((item) => !item.request && item.has_items && !item.nothing_to_pick);
        if (sendable.length === 1) setTicked([sendable[0].index]);
      })
      .catch(() => { if (live) setLoadFailed(true); });
    return () => { live = false; };
  }, [project]);
  const sent = (kbs ?? []).filter((item) => item.request);
  const toSend = (kbs ?? []).filter((item) => !item.request && item.has_items && !item.nothing_to_pick);
  const nothingLeft = kbs !== null && !toSend.length;
  const chosen = toSend.filter((item) => ticked.includes(item.index)).map((item) => item.index);
  function toggle(index: string) {
    setTicked((current) => current.includes(index) ? current.filter((item) => item !== index) : [...current, index]);
    setError("");
  }
  async function submit() {
    if (busy || !chosen.length) return;
    if (!deadline) { setError("Укажите дедлайн."); return; }
    if (deadline < today) { setError("Дедлайн уже прошёл — выберите сегодня или позже."); return; }
    setBusy(true); setError("");
    try {
      const result = await kitsetsApi.issue(project, deadline, chosen);
      const numbers = result.created.map((item) => `${item.index} — ${item.no}${item.shortfall.length ? " (недобор)" : ""}`).join(", ");
      done(`${result.message} ${numbers}`.trim(), result.reserve_error || "");
    } catch (reason) {
      setError(message(reason, "Заявки не созданы"));
      // Часть заявок могла уже уйти до отказа (КБ сняли с заказа посреди отправки): список перечитывается.
      kitsetsApi.issueState(project).then((result) => {
        if (!Array.isArray(result.assemblies)) return;
        setKbs(result.assemblies);
        // Отметки остаются, кроме КБ, которые после перечитывания уже нельзя отправить (заявка создана, КБ снята).
        const open = result.assemblies.filter((item) => !item.request && item.has_items && !item.nothing_to_pick).map((item) => item.index);
        setTicked((current) => current.filter((index) => open.includes(index)));
      }).catch(() => undefined);
    }
    finally { setBusy(false); }
  }
  const label = chosen.length ? `Отправить: ${chosen.join(", ")}` : "Отправить";
  const hint = chosen.length ? undefined
    : loadFailed ? "список КБ не загрузился — закройте окно и откройте снова"
    : kbs === null ? "загружаю список КБ"
    : nothingLeft ? "отправлять нечего" : "отметьте КБ";
  return <ProjectWindow title={`Отправить на комплектацию · ${project}`} label="Отправить на комплектацию" size="m" busy={busy} close={close}
    onSubmit={() => void submit()} primary={{ label: busy ? "Отправляю…" : label, disabled: !chosen.length, hint }}>
    <p className="page-sub">По заявке на каждую отмеченную КБ. Позиции с ГРН встают в резерв, остальные ждут поставки.</p>
    {kbs === null && !loadFailed && <div className="empty" role="status">Загрузка…</div>}
    {loadFailed && <div className="error-banner" role="alert">Нет списка КБ проекта — окно не может показать, что уйдёт.</div>}
    {kbs && kbs.length > 0 && <ul className="issue-kbs" aria-label="КБ проекта">
      {kbs.map((item) => {
        const sendable = !item.request && item.has_items && !item.nothing_to_pick;
        const run = item.run ? ` · тираж ${item.run}` : "";
        return <li key={item.index} className={sendable ? undefined : "muted"}>
          {sendable
            ? <input type="checkbox" aria-label={`Отправить ${item.index}`} checked={ticked.includes(item.index)} onChange={() => toggle(item.index)} />
            : <span aria-hidden="true" />}
          <strong>{item.index}</strong> <span>{item.name}{run}</span>
          <span className={sendable ? "issue-kb-state tone-ok" : "issue-kb-state"}>
            {item.request ? `уже отправлена: ${item.request.no} · ${item.request.status}` : item.nothing_to_pick ? item.nothing_to_pick : item.has_items ? "не отправлена" : "нет состава — отправить нельзя"}
          </span>
        </li>;
      })}
    </ul>}
    {nothingLeft
      ? sent.length > 0 && <div className="warning-inline">Все КБ уже отправлены: {sent.map((item) => `${item.index} (${item.request!.no})`).join(", ")}. Чтобы отправить КБ заново, отмените её заявку в «Комплектации».</div>
      : <label>Дедлайн<input type="date" min={today} value={deadline} onChange={(event) => { setDeadline(event.target.value); setError(""); }} /></label>}
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}

function localDay(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}
