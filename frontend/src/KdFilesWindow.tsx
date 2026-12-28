import { useEffect, useState } from "react";
import { kitsetsApi, type KdFileInOne, type KitsetAssembly, type KitsetDocument } from "./api";
import { countLabel, formatDate } from "./format";
import { ProjectWindow } from "./ProjectWindow";

export const kdFileName = (document: KitsetDocument) => document.name.replace(/^\S+\s+—\s+/, "");

/** Сколько файлов КД у КБ: привязанный чертёж жгута, отвязанные и обычные файлы — всё, что лежит в окне списка. */
export const kdCount = (assembly: KitsetAssembly) => assembly.kd.length;

export const kdCountLabel = (assembly: KitsetAssembly) => countLabel(kdCount(assembly), ["файл", "файла", "файлов"]);

/** Что открывает «Открыть КД»: «file» — общий PDF всех файлов КБ, «drawing» — чертёж жгута, когда кроме него КД нет (его рисует
 *  редактор, листом PDF он не становится); null — открывать нечего. Отвязанный чертёж — не КД. */
export const kdOpens = (assembly: KitsetAssembly): "file" | "drawing" | null =>
  assembly.kd.some((document) => document.kind !== "harness" && document.kind !== "harness_unlinked") ? "file"
    : assembly.kd.some((document) => document.kind === "harness") ? "drawing" : null;

/** Файлы КБ и чертёж жгута вместе: чертёж открывается своей кнопкой рядом с «Открыть КД». */
export const kdHasDrawingToo = (assembly: KitsetAssembly) => kdOpens(assembly) === "file" && assembly.kd.some((document) => document.kind === "harness");

/** «Открыть КД» (владелец 28.12.2026: «сделай норм кнопку открыть КД») — одним нажатием вся КД КБ одним PDF в новой вкладке. */
export function OpenKdButton({ project, assembly, openDrawing, main = false }: {
  project: string; assembly: KitsetAssembly; openDrawing: () => void; main?: boolean;
}) {
  const opens = kdOpens(assembly);
  const look = `${main ? "primary" : "secondary"} small kd-open`;
  const label = `Открыть КД ${assembly.index}`;
  if (opens === "file") return <a className={look} href={kitsetsApi.kdUrl(project, assembly.index)} target="_blank" rel="noopener" aria-label={label}
    title="Вся КД одним PDF в новой вкладке; что в PDF не переводится, названо на последнем листе">Открыть КД</a>;
  if (opens === "drawing") return <button type="button" className={look} aria-label={label} title="Чертёж жгута" onClick={openDrawing}>Открыть КД</button>;
  return null;
}

/** Список КД одной КБ окном (PRJ-18): строка на файл, действие в строке; «＋ файл» и «Создать в редакторе» сверху.
 *  Окно живёт, пока открыта карточка: после отвязки список перечитывается из карточки. */
export function KdFilesWindow({ project, assembly, canEdit, close, openDrawing, addFile, unlinkHarness, restoreHarness, removeUnlinked, detach }: {
  project: string; assembly: KitsetAssembly; canEdit: boolean; close: () => void;
  openDrawing: () => void; addFile: () => void;
  unlinkHarness: () => void; restoreHarness: (document: KitsetDocument) => void;
  removeUnlinked: (document: KitsetDocument) => void; detach: (document: KitsetDocument) => void;
}) {
  const harness = assembly.kd.find((document) => document.kind === "harness");
  // Колонка «Что это» нужна, только когда есть не просто «Файл» (чертёж в редакторе, архив на Диске).
  const plain = (document: KitsetDocument) => document.kind !== "harness" && document.kind !== "harness_unlinked" && (document.stored || !document.url);
  const showKind = assembly.kd.some((document) => !plain(document));
  const rows = [...assembly.kd].sort((a, b) => Number(b.kind === "harness") - Number(a.kind === "harness"));
  // Что вошло в общий PDF и почему нет — знает сервер, он файлы читает. Нет ответа (старый сервер, связь) — нет и столбца.
  const [inOne, setInOne] = useState<Map<string, KdFileInOne> | "reading" | null>(null);
  const merged = kdOpens(assembly) === "file";
  const ids = assembly.kd.map((document) => `${document.id}:${document.kind}`).join();
  useEffect(() => {
    setInOne(merged ? "reading" : null);
    if (!merged) return;
    let current = true;
    kitsetsApi.kdFiles(project, assembly.index)
      .then(({ files }) => { if (current) setInOne(new Map(files.map((file) => [file.id, file]))); })
      .catch(() => { if (current) setInOne(null); });
    return () => { current = false; };
  }, [project, assembly.index, ids, merged]);
  const inOneCell = (document: KitsetDocument) => {
    if (!inOne) return null;
    const file = inOne === "reading" ? undefined : inOne.get(document.id);
    return <td className={`kd-in-one${file?.reason ? " kd-left-out" : ""}`}>{inOne === "reading" ? "…" : !file ? "—"
      : file.reason ? `нет: ${file.reason}` : countLabel(file.pages, ["лист", "листа", "листов"])}</td>;
  };
  const title = rows.length ? `КД ${assembly.index} — ${kdCountLabel(assembly)}` : `КД ${assembly.index} — файлов нет`;
  return <ProjectWindow title={title} label={`КД ${assembly.index}`} size="m" close={close} onSubmit={close}>
    {(canEdit || kdOpens(assembly)) && <div className="kd-bar">
      <OpenKdButton project={project} assembly={assembly} openDrawing={openDrawing} main />
      {canEdit && <button type="button" className="secondary small" onClick={addFile}>＋ файл</button>}
      {canEdit && !harness && <button type="button" className="secondary small" onClick={openDrawing}>Создать в редакторе</button>}
    </div>}
    {rows.length === 0
      ? <div className="empty">Файлов КД у {assembly.index} нет{canEdit ? " — добавьте файл или создайте чертёж в редакторе." : "."}</div>
      : <div className="table-wrap"><table className="grid kd-list" aria-label={`Файлы КД ${assembly.index}`}>
        <thead><tr><th>Файл</th>{showKind && <th>Что это</th>}<th>Добавлен</th>{inOne && <th>В общем файле</th>}{canEdit && <th className="kb-act">Действие</th>}</tr></thead>
        <tbody>{rows.map((document) => {
          const name = kdFileName(document);
          const added = formatDate(document.uploaded_at);
          if (document.kind === "harness") return <tr key={document.id}>
            <td><button type="button" className="link-button kd-link" onClick={openDrawing}>Чертёж жгута</button></td>
            {showKind && <td className="kd-kind">Чертёж в редакторе</td>}<td className="num">{added}</td>{inOneCell(document)}
            {canEdit && <td className="kb-act"><button type="button" className="link-button" onClick={unlinkHarness}>Отвязать…</button></td>}
          </tr>;
          if (document.kind === "harness_unlinked") return <tr key={document.id} className="kd-unlinked">
            <td className="muted">Отвязанный чертёж жгута</td>{showKind && <td className="kd-kind">Чертёж в редакторе</td>}<td className="num">{added}</td>{inOneCell(document)}
            {canEdit && <td className="kb-act">
              <button type="button" className="link-button" disabled={Boolean(harness)} title={harness ? "У КБ уже есть чертёж — сначала отвяжите его" : undefined}
                onClick={() => restoreHarness(document)}>Вернуть</button>
              <button type="button" className="link-button kit-kd-delete" onClick={() => removeUnlinked(document)}>Удалить…</button>
            </td>}
          </tr>;
          return <tr key={document.id}>
            <td>{document.stored || !document.url
              ? <a className="kd-link" href={kitsetsApi.documentUrl(project, document.id)} target="_blank" rel="noopener">{name}</a>
              : <a className="kd-link" href={document.url} target="_blank" rel="noopener">{name}</a>}</td>
            {showKind && <td className="kd-kind">{document.stored || !document.url ? "Файл" : "На Диске (архив)"}</td>}<td className="num">{added}</td>{inOneCell(document)}
            {canEdit && <td className="kb-act"><button type="button" className="link-button" aria-label={`Отвязать КД ${name}`} onClick={() => detach(document)}>Отвязать…</button></td>}
          </tr>;
        })}</tbody>
      </table></div>}
  </ProjectWindow>;
}
