import { kitsetsApi, type KitsetAssembly, type KitsetDocument } from "./api";
import { countLabel, formatDate } from "./format";
import { ProjectWindow } from "./ProjectWindow";

export const kdFileName = (document: KitsetDocument) => document.name.replace(/^\S+\s+—\s+/, "");

/** Сколько файлов КД у КБ: привязанный чертёж жгута, отвязанные и обычные файлы — всё, что лежит в окне списка. */
export const kdCount = (assembly: KitsetAssembly) => assembly.kd.length;

export const kdCountLabel = (assembly: KitsetAssembly) => countLabel(kdCount(assembly), ["файл", "файла", "файлов"]);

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
  const title = rows.length ? `КД ${assembly.index} — ${kdCountLabel(assembly)}` : `КД ${assembly.index} — файлов нет`;
  return <ProjectWindow title={title} label={`КД ${assembly.index}`} size="m" close={close} onSubmit={close}>
    {canEdit && <div className="kd-bar">
      <button type="button" className="secondary small" onClick={addFile}>＋ файл</button>
      {!harness && <button type="button" className="secondary small" onClick={openDrawing}>Создать в редакторе</button>}
    </div>}
    {rows.length === 0
      ? <div className="empty">Файлов КД у {assembly.index} нет{canEdit ? " — добавьте файл или создайте чертёж в редакторе." : "."}</div>
      : <div className="table-wrap"><table className="grid kd-list" aria-label={`Файлы КД ${assembly.index}`}>
        <thead><tr><th>Файл</th>{showKind && <th>Что это</th>}<th>Добавлен</th>{canEdit && <th className="kb-act">Действие</th>}</tr></thead>
        <tbody>{rows.map((document) => {
          const name = kdFileName(document);
          const added = formatDate(document.uploaded_at);
          if (document.kind === "harness") return <tr key={document.id}>
            <td><button type="button" className="link-button kd-link" onClick={openDrawing}>Чертёж жгута</button></td>
            {showKind && <td>Чертёж в редакторе</td>}<td className="num">{added}</td>
            {canEdit && <td className="kb-act"><button type="button" className="link-button" onClick={unlinkHarness}>Отвязать…</button></td>}
          </tr>;
          if (document.kind === "harness_unlinked") return <tr key={document.id} className="kd-unlinked">
            <td className="muted">Отвязанный чертёж жгута</td>{showKind && <td>Чертёж в редакторе</td>}<td className="num">{added}</td>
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
            {showKind && <td>{document.stored || !document.url ? "Файл" : "На Диске (архив)"}</td>}<td className="num">{added}</td>
            {canEdit && <td className="kb-act"><button type="button" className="link-button" aria-label={`Отвязать КД ${name}`} onClick={() => detach(document)}>Отвязать…</button></td>}
          </tr>;
        })}</tbody>
      </table></div>}
  </ProjectWindow>;
}
