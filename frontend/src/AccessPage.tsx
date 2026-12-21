import { useEffect, useState } from "react";
import { DataTable, type DataColumn } from "./DataTable";
import { ApiTokens } from "./ApiTokens";
import { accessApi, type AccessLevel, type AccessMode, type AccessOverview, type AccessRow, type AccessSetting } from "./api";
import { useLeaveAsk, useUnsavedGuard } from "./EditSection";
import { BLOCKS, NAV } from "./navigation";
import { useCollapsedGroups } from "./useCollapsedGroups";
import "./AccessPage.css";

/** NAV-ACCESS «Доступы» (SUPPLYMAP Portal.gs portalAccessGet/portalAccessSave, PortalApp.html openAccessHub and the
 *  per-person «Доступ» of «Сотрудники»): the level × section matrix and personal exceptions that are stronger than the
 *  level (owner 04.10.2026, docs/migration/access-levels-plan.md). The columns of the matrix are the levels the server
 *  lists (14.10.2026: seven, «Администратор» gone, «Менеджер по проектам» and «Кладовщик» added): «Суперадминистратор»
 *  is always full and not editable (`full` in the answer), the others are edited here. An empty cell = «закрыт»; a person's exception left empty = «как у уровня». */

const MODE_LABEL: Record<AccessSetting, string> = { none: "закрыт", view: "просмотр", edit: "полный" };
/** The chip's colour is the app's tone of the mode (green / blue / red), the same classes as the statuses elsewhere. */
const MODE_TONE: Record<AccessSetting, string> = { none: "tone-danger", view: "tone-info", edit: "tone-ok" };
const FIXED_FULL_HINT = "Всегда полный доступ";
const errorText = (reason: unknown, fallback: string) => reason instanceof Error ? reason.message : fallback;

type Tab = "levels" | "people" | "tokens";
type Section = AccessOverview["sections"][number] & { group: string; apiLabel: string };
type Option = [value: AccessSetting | "", label: string];

/** Rights that narrow another section (the setter's, owner 20.11.2026): shown in that section's block, right after it
 *  (the server lists them next to it), under their own label. */
const PARENT_SECTIONS: Record<string, string> = { erprefadd: "erpref", etksizes: "techcards" };

const ACCESS_TAB_LABELS: Record<string, string> = {
  erpref: "База данных — справочники",
  erptctpl: "База данных — шаблоны техкарт",
  tcgen: "Генератор техкарт в проектах",
  // Два права отгрузки читались по названию экрана «Приёмка с производства» (проход 21.12, ADM-10): имя права, как в журнале.
  shipping: "Отгрузка — данные отправок (менеджер)",
  shipping_goods: "Отгрузка — складские действия",
  // Два права на одном экране «Комплектация и выдача» и два экрана «Оборудование» — по названию экрана их не отличить
  // (проход по администрированию 08.12, ADMIN-09): имя права, а не экрана.
  fulfillment: "Комплектация — набор (резерв)",
  handout: "Выдача и возвраты со списанием",
  myops: "Задания (мои операции)",
  production: "Планирование и производственный план",
};

/** «Печать документов» and «Сканирование документов» (owner 02.11 took them out of the regular matrix, 21.12 gave them a
 *  block of their own): the same stored rights the server checks, shown apart so a narrowing is never an accident. */
const DOCUMENT_KEYS = ["print", "scan"];
const DOCUMENTS_TITLE = "Документы: печать и сканирование";
const DOCUMENTS_HINT = "Печать чертежей, документов и маркировки (этикетки на проводе), задания сканеру. Сохраняется вместе с матрицей, права те же, что проверяет сервер.";
/** `print` also gates the marking-label print (Godex, workflows/marking_labels.py): the row says so. */
const DOCUMENT_LABELS: Record<string, string> = { print: "Печать документов и маркировки" };

function documentSections(sections: AccessOverview["sections"]): Section[] {
  return sections.filter(({ key }) => DOCUMENT_KEYS.includes(key)).sort((a, b) => DOCUMENT_KEYS.indexOf(a.key) - DOCUMENT_KEYS.indexOf(b.key)).map((section) => ({ ...section, label: DOCUMENT_LABELS[section.key] ?? section.label, group: DOCUMENTS_TITLE, apiLabel: section.label }));
}

/** Presentation only: keys and complete stored rows remain untouched when permissions are saved. */
function sectionsForDisplay(sections: AccessOverview["sections"]): Section[] {
  return uniqueLabels(sections.filter(({ key }) => !DOCUMENT_KEYS.includes(key)).map((section) => {
    const parent = PARENT_SECTIONS[section.key];
    const owner = parent ?? section.key;
    const screens = NAV.filter((item) => !item.fullAccessOnly
      && (item.permission === owner || item.anyPermission?.includes(owner)));
    const block = BLOCKS.find(({ id }) => id === (section.key === "tcgen" ? "prod" : screens[0]?.block));
    return {
      ...section,
      label: ACCESS_TAB_LABELS[section.key] ?? (parent || !screens.length ? section.label : screens.map((item) => item.label).join(" · ")),
      group: block?.title ?? "Другие разделы",
      apiLabel: section.label,
    };
  })).sort((left, right) => {
    const order = (group: string) => { const index = BLOCKS.findIndex(({ title }) => title === group); return index < 0 ? BLOCKS.length : index; };
    return order(left.group) - order(right.group);
  });
}

/** Two rows never read the same: a repeated name falls back to the server's own label of the right, then to its key. */
function uniqueLabels(rows: Section[]): Section[] {
  const count = (label: string, list: Section[]) => list.filter((row) => row.label === label).length;
  const named = rows.map((row) => count(row.label, rows) > 1 ? { ...row, label: row.apiLabel } : row);
  return named.map((row) => count(row.label, named) > 1 ? { ...row, label: `${row.label} (${row.key})` } : row);
}

/** The level matrix has three states of a cell: an empty cell and a stored `none` both read «закрыт». */
const matrixCell = (row: AccessRow | undefined, section: string): AccessSetting | "" => {
  const mode = row?.[section];
  return !mode || mode === "none" ? "" : mode;
};
const MATRIX_OPTIONS: Option[] = [["", MODE_LABEL.none], ["view", MODE_LABEL.view], ["edit", MODE_LABEL.edit]];
const EXCEPTION_OPTIONS: Option[] = [["", "как у уровня"], ["none", MODE_LABEL.none], ["view", MODE_LABEL.view], ["edit", MODE_LABEL.edit]];

/** The level's sections as the server computes them: what it has with nothing stored (superadmin/admin: everything on
 *  edit) with the stored row on top; `none` closes. */
export function levelModes(data: AccessOverview, level: string): Partial<Record<string, AccessMode>> {
  const result: Partial<Record<string, AccessMode>> = { ...(data.defaults[level] ?? {}) };
  for (const [section, mode] of Object.entries(data.matrix[level] ?? {})) {
    if (mode === "none") delete result[section];
    else if (mode) result[section] = mode;
  }
  return result;
}

const shown = (mode: AccessMode | undefined) => MODE_LABEL[mode ?? "none"];

/** The small padlock of a cell that cannot be reduced (drawn, not an emoji: it takes the text colour and size). */
function LockIcon() {
  return <svg className="access-lock" viewBox="0 0 12 12" width="10" height="10" aria-hidden="true" focusable="false">
    <path d="M3.6 5.2V3.7a2.4 2.4 0 0 1 4.8 0v1.5" fill="none" stroke="currentColor" strokeWidth="1.3" />
    <rect x="2" y="5.2" width="8" height="5.6" rx="1.3" fill="currentColor" />
  </svg>;
}

/** The always-full cell of superadmin/admin: the mode word and a padlock, no list to open. */
function FixedFullCell() {
  return <span className="access-pill tone-ok access-fixed" title={FIXED_FULL_HINT}>
    {MODE_LABEL.edit}<LockIcon />
  </span>;
}

/** A cell as a compact chip: the tone of the effective mode picks the colour, an empty cell stays pale. The native
 *  select lies invisibly over the chip, so the list keeps its full wording while the cell stays short. */
function AccessCell({ label, value, effective, text, options, changed, onChange }: {
  label: string;
  value: AccessSetting | "";
  /** The mode the cell amounts to: its own, or what the level gives when the cell is empty. */
  effective: AccessSetting;
  /** What the chip says. */
  text: string;
  options: Option[];
  changed?: boolean;
  onChange: (value: string) => void;
}) {
  const classes = ["access-pill", "access-cell", `access-${effective}`, MODE_TONE[effective], value ? "access-set" : "access-default", changed ? "access-changed" : ""];
  return <span className={classes.join(" ").trim()}>
    {text}
    <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>
      {options.map(([mode, optionLabel]) => <option key={mode} value={mode}>{optionLabel}</option>)}
    </select>
  </span>;
}

/** One line of marks. The longer rule sits in the «?» tooltip: an empty cell closes the section, «просмотр» is
 *  without editing, a person's exception is stronger than the level. */
function Legend() {
  return <div className="access-legend" role="group" aria-label="Обозначения">
    <span className="access-pill tone-ok access-set">полный</span>
    <span className="access-pill tone-info access-set">просмотр</span>
    <span className="access-pill tone-danger access-default access-none">закрыт</span>
    <span className="access-pill tone-info access-set access-changed">просмотр</span>
    <span>не сохранено</span>
    <span className="access-pill tone-ok access-fixed"><LockIcon /></span>
    <span>всегда полный доступ</span>
    <span className="access-help" tabIndex={0} role="note" aria-label="Подсказка"
      title="Пустая ячейка — раздел закрыт, «просмотр» — без правки. Исключение по сотруднику сильнее уровня.">?</span>
  </div>;
}

function withCell(row: AccessRow, section: string, value: string): AccessRow {
  const next = { ...row };
  if (value) next[section] = value as AccessSetting;
  else delete next[section];
  return next;
}

const ACCESS_SCOPE = "access";
const sameAccess = (left: AccessRow, right: AccessRow) => {
  const keys = new Set([...Object.keys(left), ...Object.keys(right)]);
  return [...keys].every((key) => (left[key] ?? "") === (right[key] ?? ""));
};

/** The request body: the rows that still open something (a level left out is closed). */
function filledRows(matrix: Record<string, AccessRow>): Record<string, AccessRow> {
  return Object.fromEntries(Object.entries(matrix).filter(([, row]) => Object.values(row).some(Boolean)));
}

export function AccessPage({ viewerId }: { viewerId: string }) {
  const [leave, leaveWindow] = useLeaveAsk();
  const groups = useCollapsedGroups(`erp-access-collapsed:${viewerId}`);
  const [data, setData] = useState<AccessOverview | null>(null);
  const [tab, setTab] = useState<Tab>("levels");
  const [matrix, setMatrix] = useState<Record<string, AccessRow>>({});
  const [personId, setPersonId] = useState("");
  const [personal, setPersonal] = useState<AccessRow>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function load() {
    const loaded = await accessApi.overview();
    setData(loaded);
    setMatrix(loaded.matrix);
    return loaded;
  }

  useEffect(() => {
    load().catch((reason) => setError(errorText(reason, "Не удалось загрузить доступы")));
  }, []);

  async function run(operation: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setNotice(await operation());
    } catch (reason) {
      setError(errorText(reason, "Ошибка"));
    } finally {
      setBusy(false);
    }
  }

  const saveLevels = () => run(async () => {
    await accessApi.saveLevels(filledRows(matrix));
    await load();
    return "Доступы уровней сохранены. Люди увидят изменения при следующем обновлении страницы.";
  });

  function choosePerson(id: string) {
    const open = () => { setPersonId(id); setPersonal(data?.users.find((user) => user.id === id)?.access ?? {}); };
    if (personalDirty) leave(open, ACCESS_SCOPE); else open();
  }

  const savePerson = () => run(async () => {
    const person = data?.users.find((user) => user.id === personId);
    if (!person) return "";
    const saved = await accessApi.saveUser(person.id, personal);
    const loaded = await load();
    setPersonal(loaded.users.find((user) => user.id === person.id)?.access ?? saved.access);
    return `Исключения сохранены: ${person.name}`;
  });

  const levelOf = (key: string) => data?.levels.find((level) => level.key === key);
  const levelLabel = (key: string) => levelOf(key)?.label ?? key;
  const person = data?.users.find((user) => user.id === personId);
  const personLevel = person && (levelOf(person.access_level) ?? { key: person.access_level, label: person.access_level, full: false });
  const editable = data?.levels.filter((level) => !level.full) ?? [];
  const cellChanged = (level: string, section: string) =>
    matrixCell(matrix[level], section) !== matrixCell(data?.matrix[level], section);
  const matrixDirty = data !== null && editable.some((level) => data.sections.some((section) => cellChanged(level.key, section.key)));
  const sections = sectionsForDisplay(data?.sections ?? []);
  const documents = documentSections(data?.sections ?? []);
  const personalDirty = !!person && !sameAccess(personal, person.access);
  // Leaving with unsaved cells (another section of the menu, closing the tab) or switching person asks first.
  useUnsavedGuard(matrixDirty || personalDirty, "Доступы", ACCESS_SCOPE);

  const matrixColumns: DataColumn<Section>[] = data ? [
    { key: "section", title: "Раздел", value: (section) => section.label, wrap: true },
    ...data.levels.map((level): DataColumn<Section> => ({
      key: level.key,
      title: level.label,
      hint: level.full ? `${level.label} — ${FIXED_FULL_HINT.toLowerCase()}` : level.label,
      value: (section) => level.full ? MODE_LABEL.edit : MODE_LABEL[matrixCell(matrix[level.key], section.key) || "none"],
      render: (section) => {
        if (level.full) return <FixedFullCell />;
        const value = matrixCell(matrix[level.key], section.key);
        return <AccessCell
          label={`${section.label} · ${level.label}`}
          value={value}
          effective={value || "none"}
          text={MODE_LABEL[value || "none"]}
          options={MATRIX_OPTIONS}
          changed={cellChanged(level.key, section.key)}
          onChange={(next) => setMatrix({ ...matrix, [level.key]: withCell(matrix[level.key] ?? {}, section.key, next) })}
        />;
      },
    })),
  ] : [];

  const personColumns = (level: AccessLevel): DataColumn<Section>[] => data ? [
    { key: "section", title: "Раздел", value: (section) => section.label, wrap: true, grow: true },
    {
      key: "level", title: `У уровня «${level.label}»`, width: 240,
      value: (section) => shown(levelModes(data, level.key)[section.key]),
      render: (section) => {
        const mode = levelModes(data, level.key)[section.key] ?? "none";
        return <span className={`access-pill access-${mode} ${MODE_TONE[mode]} access-default`}>{MODE_LABEL[mode]}</span>;
      },
    },
    {
      key: "personal", title: "Исключение", width: 240,
      value: (section) => personal[section.key] ? MODE_LABEL[personal[section.key]!] : "",
      render: (section) => {
        if (level.full) return <FixedFullCell />;
        const value = personal[section.key] ?? "";
        const fallback = levelModes(data, level.key)[section.key];
        return <AccessCell
          label={`Исключение: ${section.label}`}
          value={value}
          effective={value || fallback || "none"}
          text={value ? MODE_LABEL[value] : "как у уровня"}
          options={EXCEPTION_OPTIONS}
          onChange={(next) => setPersonal(withCell(personal, section.key, next))}
        />;
      },
    },
  ] : [];

  return <section className="page access-page">
    <header className="page-head"><h1>Доступы</h1></header>
    {leaveWindow}
    <div className="access-bar">
      <div className="shipping-tabs">
        <button className={tab === "levels" ? "secondary active" : "secondary"} onClick={() => setTab("levels")}>Уровни × разделы</button>
        <button className={tab === "people" ? "secondary active" : "secondary"} onClick={() => setTab("people")}>Исключения по сотрудникам</button>
        <button className={tab === "tokens" ? "secondary active" : "secondary"} onClick={() => setTab("tokens")}>Токены API</button>
      </div>
      {data && tab === "levels" && <Legend />}
    </div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner">{notice}</div>}
    {data && tab === "levels" && <>
      <div className="access-matrix">
        <DataTable label="Матрица доступов" rows={sections} rowKey={(section) => section.key} columns={matrixColumns}
          groupBy={(section) => section.group} collapsibleGroups collapsedGroups={groups.collapsed} onToggleCollapsedGroup={groups.toggle}
          groupNote={(_name, rows) => {
            const changed = rows.reduce((count, section) => count + editable.filter((level) => cellChanged(level.key, section.key)).length, 0);
            return changed > 0 ? <> · <span className="access-dirty-note">{changed} не сохранено</span></> : null;
          }} emptyText="Разделов нет" />
      </div>
      {documents.length > 0 && <div className="access-docs">
        <h2>{DOCUMENTS_TITLE}</h2>
        <p className="page-sub">{DOCUMENTS_HINT}</p>
        <DataTable label="Печать и сканирование документов" rows={documents} rowKey={(section) => section.key} columns={matrixColumns} compactBelow={10} emptyText="Разделов нет" />
      </div>}
      <div className={matrixDirty ? "form-actions access-savebar dirty" : "form-actions access-savebar"}>
        <button className="primary small" disabled={busy || !matrixDirty} onClick={() => void saveLevels()}>Сохранить доступы уровней</button>
        <button className="secondary small" disabled={busy || !matrixDirty} onClick={() => setMatrix(data.matrix)}>Отменить правки</button>
        {matrixDirty && <span className="access-dirty-note">Есть несохранённые правки</span>}
      </div>
    </>}
    {tab === "tokens" && <ApiTokens />}
    {data && tab === "people" && <article className="access-people">
      <div className="filters">
        <select aria-label="Сотрудник" value={personId} onChange={(event) => choosePerson(event.target.value)}>
          <option value="">Выберите сотрудника…</option>
          {data.users.map((user) => {
            const count = Object.keys(user.access).length;
            return <option key={user.id} value={user.id}>
              {user.name} · {levelLabel(user.access_level)}{user.active ? "" : " · отключён"}{count ? ` · исключений: ${count}` : ""}
            </option>;
          })}
        </select>
        {/* The save button sits with the person, not floating over the table rows (ADMIN-15). */}
        {person && personLevel && !personLevel.full && <>
          <button className="primary small" disabled={busy || !personalDirty} onClick={() => void savePerson()}>Сохранить исключения</button>
          {personalDirty && <span className="access-dirty-note">Есть несохранённые правки</span>}
        </>}
      </div>
      {person && personLevel ? <>
        <DataTable label={`Исключения: ${person.name}`} rows={sections} rowKey={(section) => section.key} columns={personColumns(personLevel)} groupBy={(section) => section.group} />
        {documents.length > 0 && <div className="access-docs">
          <h2>{DOCUMENTS_TITLE}</h2>
          <DataTable label={`Исключения, документы: ${person.name}`} rows={documents} rowKey={(section) => section.key} columns={personColumns(personLevel)} compactBelow={10} emptyText="Разделов нет" />
        </div>}
      </> : <p className="page-sub">Исключения нужны, чтобы дать человеку раздел, закрытый его уровню, или отнять открытый.</p>}
    </article>}
  </section>;
}
