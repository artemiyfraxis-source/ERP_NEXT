// «Производство» → «Паспорта» (владелец 01.12.2026: «где они будут храниться; там так же карточка проекта и к каждому
// заводскому номеру паспорт»). Список — строка на проект: заказчик, паспортов из изделий, последняя дата. Клик — карточка
// проекта в окне: КБ проекта, под каждой изделия по заводским номерам с состоянием паспорта и «Открыть» (электронный
// паспорт), «PDF» (архив), «Печать». Нет паспорта — почему. Номеров заданий «ПЗ-…» нет (их нет и в ответе сервера).
import { useEffect, useState } from "react";
import { failureText, productionApi, type PassportBatch, type PassportItem, type PassportProject, type PassportProjectCard } from "./api";
import { printPassportPdf } from "./coaxPassportPrint";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDay } from "./format";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import { LEGACY_BORDER, capitalized } from "./vswrLegacyBorder";
import "./productionPassports.css";

/* Старый «на границе» (до 04.12.2026): статус сервера `border` — серия не закрыта; одна фраза на строку — слова
   `vswrLegacyBorder` по состоянию серии с сервера (`border_state`: новый замер или решение контролёра), причина рядом
   не повторяется. */
const STATUS_TEXT: Record<PassportItem["status"], string> = {
  issued: "Выдан", ready: "Готов к выдаче", rejected: "Не принято ОТК", rework: "На доработке", border: capitalized(LEGACY_BORDER.open.word), unmeasured: "Не измерено", no_number: "Номер не выдан", not_accepted: "Не принято ОТК", accepted_open_box: "Принято, коробка не закрыта", held: "Ждёт подтверждения контролёра",
  etk_unread: "ЭТК не прочитана",
};
const STATUS_TONE: Record<PassportItem["status"], "success" | "info" | "danger" | "neutral" | "warning"> = {
  issued: "success", ready: "info", rejected: "danger", rework: "warning", border: "warning", unmeasured: "neutral", no_number: "warning", not_accepted: "neutral", accepted_open_box: "info", held: "warning", etk_unread: "warning",
};

/** Причина, повторяющая подпись статуса («не принято ОТК» рядом с «Не принято ОТК»), показывается один раз. */
const sameText = (a: string, b: string) => a.trim().toLocaleLowerCase("ru") === b.trim().toLocaleLowerCase("ru");

type Reissue = (item: { pdf_url: string }, name: string) => Promise<void>;

const BATCH_STATUS: Record<PassportBatch["status"], { text: string; tone: "success" | "info" | "neutral" }> = {
  issued: { text: "Выдан", tone: "success" }, ready: { text: "Готов к выдаче", tone: "info" }, not_accepted: { text: "Не принято ОТК", tone: "neutral" },
};

const projectColumns: DataColumn<PassportProject>[] = [
  { key: "project", title: "Проект", value: (row) => row.project, render: (row) => <b>{row.project}</b> },
  { key: "customer", title: "Заказчик", value: (row) => row.customer ?? "", grow: true, wrap: true },
  { key: "passports", title: "Паспортов", value: (row) => row.passports, numeric: true,
    render: (row) => <span>{row.passports} <span className="muted">из {row.items}</span></span> },
  { key: "issued", title: "Выдано", value: (row) => row.issued, numeric: true },
  { key: "last", title: "Последняя выдача", value: (row) => row.last_issued ?? "", render: (row) => formatDay(row.last_issued) },
];

export function ProductionPassports() {
  const [projects, setProjects] = useState<PassportProject[] | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState("");

  async function load() {
    setError("");
    try { setProjects((await productionApi.passportProjects()).projects); }
    catch (reason) { setError(failureText(reason, "Паспорта не загружены")); setProjects([]); }
  }

  useEffect(() => { void load(); }, []);

  return <section className="panel passports" aria-label="Паспорта">
    {error && <div className="error-banner" role="alert">{error}</div>}
    {projects === null && <p className="empty">Загрузка…</p>}
    {projects !== null && !projects.length && !error && <p className="empty">Паспортов пока нет — паспорт появляется, когда ОТК примет изделие («Годен») или партию («Принять партию») в карточке задания ОТК.</p>}
    {projects !== null && projects.length > 0 && <DataTable rows={projects} columns={projectColumns} rowKey={(row) => row.project} label="Паспорта по проектам"
      searchText={(row) => row.numbers ?? []} storageKey="production-passports" exportName="Паспорта по проектам" phoneCards={false}
      onRowClick={(row) => setOpen(row.project)} rowTitle={(row) => `Карточка проекта ${row.project}`} />}
    {open && <PageWindow label={`Паспорта — проект ${open}`} size="table" dismissable close={() => { setOpen(""); void load(); }}>
      <PassportProjectView project={open} close={() => { setOpen(""); void load(); }} />
    </PageWindow>}
  </section>;
}

export function PassportProjectView({ project, close }: { project: string; close: () => void }) {
  const [card, setCard] = useState<PassportProjectCard | null>(null);
  const [error, setError] = useState("");

  async function load() {
    setError("");
    try { setCard(await productionApi.passportProject(project)); }
    catch (reason) { setError(failureText(reason, "Карточка проекта не загружена")); }
  }

  useEffect(() => { setCard(null); void load(); }, [project]);

  function print(item: { pdf_url: string; status: string }) {
    printPassportPdf(item.pdf_url);
    // Первая печать «Годно» кладёт паспорт в архив — состояние меняется на «Выдан».
    if (item.status === "ready") window.setTimeout(() => void load(), 1500);
  }

  const [reissuing, setReissuing] = useState<{ pdf_url: string; name: string } | null>(null);

  async function reissue(item: { pdf_url: string }, name: string) { setReissuing({ pdf_url: item.pdf_url, name }); }

  return <section className="panel passport-card passport-fit">
    <div className="passport-window-head">
      <h2>Паспорта — проект {project}</h2>
      <button type="button" className="secondary" onClick={close}>Закрыть</button>
    </div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {!error && !card && <p className="empty">Загрузка…</p>}
    {card && <PassportProjectBody card={card} print={print} reissue={reissue} />}
    {reissuing && <ReissueWindow target={reissuing} close={() => setReissuing(null)} done={() => { setReissuing(null); void load(); }} />}
  </section>;
}

/** «Перевыпустить» в окне (правило «правка — окнами»): причина обязательна, прежняя версия остаётся в архиве. */
function ReissueWindow({ target, close, done }: { target: { pdf_url: string; name: string }; close: () => void; done: () => void }) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true); setError("");
    try { await productionApi.reissuePassport(target.pdf_url, reason.trim()); done(); }
    catch (failure) { setError(failureText(failure, "Паспорт не перевыпущен")); setBusy(false); }
  }

  return <PageWindow label={`Перевыпуск паспорта ${target.name}`} size="s" close={close}>
    <form className="panel" onSubmit={(event) => { event.preventDefault(); if (reason.trim() && !busy) void submit(); }}>
      <h2>Перевыпуск паспорта {target.name}</h2>
      <p className="muted">Новая версия по тому же замеру, PDF строится заново. Прежняя версия остаётся в архиве.</p>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <label>Причина перевыпуска
        <textarea value={reason} onChange={(event) => setReason(event.target.value)} rows={3} maxLength={1000} required autoFocus />
      </label>
      <div className="form-actions">
        <button type="submit" disabled={busy || !reason.trim()}>Перевыпустить</button>
        <button type="button" className="secondary" onClick={close}>Отмена</button>
      </div>
    </form>
  </PageWindow>;
}

/** Паспорт на партию: одна строка на задание — номер «ПС.….П1», сколько изделий принято, диапазон заводских номеров. */
function PassportBatchTable({ batches, print, reissue }: { batches: PassportBatch[]; print: (item: { pdf_url: string; status: string }) => void; reissue: Reissue }) {
  return <div className="passport-scroll"><table className="passport-items passport-batches" aria-label="Паспорта на партию">
    <thead><tr><th scope="col">Паспорт на партию</th><th scope="col">Принято</th><th scope="col">Заводские №</th><th scope="col">Статус</th><th scope="col">Дата</th><th scope="col" aria-label="Действия" /></tr></thead>
    <tbody>{batches.map((batch) => <tr key={batch.task_id}>
      <td className="fn">{batch.number}</td>
      <td className="num">{batch.quantity} из {batch.task_quantity} шт</td>
      <td className="fn">{batch.numbers || "—"}</td>
      <td><StatusChip status={BATCH_STATUS[batch.status].text} tone={BATCH_STATUS[batch.status].tone} />
        {batch.version && batch.version > 1 ? <span className="muted"> · версия {batch.version}</span> : null}</td>
      <td className="num">{formatDay(batch.issued_local || batch.issued_at)}</td>
      <td className="passport-note">{batch.pdf_url ? <span className="passport-actions">
        {batch.public_url && <a className="link-button" href={batch.public_url} target="_blank" rel="noopener noreferrer">Открыть</a>}
        <a className="link-button" href={batch.pdf_url} target="_blank" rel="noopener">PDF</a>
        <button type="button" className="link-button" aria-label={`Печать ${batch.number}`} onClick={() => print(batch)}>Печать</button>
        {batch.reissuable && <button type="button" className="link-button" aria-label={`Перевыпустить ${batch.number}`} onClick={() => void reissue(batch, batch.number)}>Перевыпустить</button>}
      </span> : <span className="muted">{batch.reason}</span>}</td>
    </tr>)}</tbody>
  </table></div>;
}

/** Изделий под заголовком КБ: свои строки и принятые в паспортах на партию (паспорт на партию — один на много изделий). */
const kbItems = (kb: PassportProjectCard["kbs"][number]) =>
  kb.items.length + (kb.batches ?? []).reduce((sum, batch) => sum + (batch.quantity || 0), 0);

function PassportProjectBody({ card, print, reissue }: { card: PassportProjectCard; print: (item: { pdf_url: string; status: string }) => void; reissue: Reissue }) {
  return <>
    <dl className="passport-head">
      <div><dt>Проект</dt><dd>{card.project}</dd></div>
      <div><dt>Заказчик</dt><dd>{card.customer || "не указан в плане"}</dd></div>
      <div><dt>Паспортов</dt><dd className="num">{card.passports} из {card.items}</dd></div>
    </dl>
    {card.kbs.map((kb) => <section key={kb.item} className="passport-kb" aria-label={kb.item}>
      <h3>{kb.item}{kb.name && <span className="muted"> · {kb.name}</span>}<span className="page-count" title="Изделий в строках ниже">{kbItems(kb)} шт</span></h3>
      {kb.batches && kb.batches.length > 0 && <PassportBatchTable batches={kb.batches} print={print} reissue={reissue} />}
      {(kb.items.length > 0 || !kb.batches?.length) && <div className="passport-scroll"><table className="passport-items">
        <thead><tr><th scope="col">Заводской №</th><th scope="col">Паспорт</th><th scope="col">Дата</th><th scope="col" aria-label="Действия" /></tr></thead>
        <tbody>{kb.items.map((item, index) => <tr key={item.factory_number ?? `none-${index}`}>
          <td className="fn">{item.factory_number ?? "—"}</td>
          <td><StatusChip status={item.status === "border" ? capitalized(LEGACY_BORDER[item.border_state ?? "open"].word) : STATUS_TEXT[item.status]}
            tone={STATUS_TONE[item.status]} />
            {item.version && item.version > 1 ? <span className="muted"> · версия {item.version}</span> : null}</td>
          <td className="num">{formatDay(item.issued_local || item.issued_at || item.measured_on)}</td>
          <td>{item.pdf_url ? <span className="passport-actions">
            {item.public_url && <a className="link-button" href={item.public_url} target="_blank" rel="noopener noreferrer">Открыть</a>}
            <a className="link-button" href={item.pdf_url} target="_blank" rel="noopener">PDF</a>
            <button type="button" className="link-button" onClick={() => print(item)}>Печать</button>
            {item.reissuable && <button type="button" className="link-button" aria-label={`Перевыпустить ${item.factory_number ?? ""}`} onClick={() => void reissue(item, item.factory_number ?? "")}>Перевыпустить</button>}
          </span> : <span className="muted">{item.status === "border" || sameText(item.reason, STATUS_TEXT[item.status]) ? "" : item.reason}</span>}</td>
        </tr>)}</tbody>
      </table></div>}
    </section>)}
  </>;
}
