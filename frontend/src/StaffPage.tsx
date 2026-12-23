import { PageWindow } from "./PageWindow";
import "./staffForm.css";
import { useEffect, useMemo, useState } from "react";
import { identityApi, staffApi, type Employee, type EmployeeCreate, type StaffDirectory } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { RowActionMenu } from "./RowActionMenu";
import { StatusChip } from "./StatusChip";
import { SuggestInput } from "./SuggestInput";
import { NBSP, countLabel, formatDate } from "./format";
import { formatServerClock, formatServerMoment, parseServerTime, shopNow, viewerDay } from "./serverTime";

/** ID-8 «Сотрудники» (SUPPLYMAP Staff.gs portalStaffGet/portalStaffSave): the administrator creates and
 *  edits employees and keeps the department list. The PIN (6–8 digits) and the optional password are set here and
 *  never shown again; the list says whether a PIN is assigned (`pinSet`). Кадровые поля «Личной карточки»
 *  (табельный номер, должность, квалификация, «в должности с», руководитель) and the department heads live here too.
 *  Доступ — уровень (owner 04.10.2026) плюс два флага человека, «Монтажник» и «Мастер площадки»; the levels
 *  «Суперадминистратор» is given and taken only by a superadministrator. */

/** `managerText` is what the manager field shows; `manager_id` is set only when it names someone from the list. */
type Draft = EmployeeCreate & { active: boolean; managerText: string };

const EMPTY_DRAFT: Draft = {
  login: "", email: "", name: "", department: "", access_level: "operator", site: "", password: "", pin: "",
  shop_worker: false, site_master: false,
  personnel_number: "", job_title: "", qualification: "", job_since: null, manager_id: null, active: true, managerText: "",
};
/** Server field ids in Russian, so a refusal never reads «поле «name» — …» (ADM-11). */
const FIELD_LABELS: Record<string, string> = {
  name: "ФИО", login: "Логин", email: "E-mail", password: "Пароль", pin: "PIN", department: "Отдел", site: "Площадка",
  access_level: "Уровень доступа", personnel_number: "Табельный номер", job_title: "Должность", qualification: "Категория / квалификация",
  job_since: "В должности с", manager_id: "Руководитель",
};
const errorText = (reason: unknown, fallback: string) => reason instanceof Error
  ? reason.message.replace(/поле «([\w.]+)»/g, (whole, field: string) => FIELD_LABELS[field] ? `поле «${FIELD_LABELS[field]}»` : whole)
  : fallback;
/** What the administrator hands over to a new employee; shown once, kept only in this page's state. */
type Credentials = { name: string; login: string; password: string | null; pin: string };
/** How long the credentials stay on the screen. */
const CREDENTIALS_MS = 2 * 60 * 1000;
/** What blocks «Завести» / «Сохранить» before the server is asked: the rules of the server, shown beside the button. */
function draftProblem(draft: Draft): string {
  if (!draft.name.trim()) return "Укажите ФИО";
  const pin = draft.pin.trim();
  if (pin && !/^\d{6,8}$/.test(pin)) return "PIN — 6–8 цифр";
  // Code points, as the server counts them (not UTF-16 units).
  const passwordLength = [...draft.password].length;
  if (draft.password && (passwordLength < 8 || passwordLength > 128)) return "Пароль — от 8 до 128 символов";
  return "";
}
type LoginLock = NonNullable<Employee["login_locks"]>[number];
/** How much is closed: every device there is, all new ones, some of those people sign in on, only signatures and approvals. */
const lockWeight = (lock: LoginLock) => lock.everywhere ? 3 : lock.sign_in === false ? 0 : lock.new_devices ? 2 : 1;
/** «до 14:32», tomorrow and later «до 23.12 14:32» — the end of a sign-in lock, by the shop's clock. */
const lockTime = (iso: string) => viewerDay(iso) === viewerDay(shopNow()) ? formatServerClock(iso) : formatServerMoment(iso);
/** What is still closed now (the list may be read a while ago), the most of it first. A version that knew no devices
 *  answered only when the sign-in opens. */
const locksNow = (user: Employee): LoginLock[] =>
  (user.login_locks ?? (user.login_locked_until ? [{ what: "вход", until: user.login_locked_until, new_devices: false, everywhere: true }] : []))
    .filter((lock) => (parseServerTime(lock.until)?.getTime() ?? 0) > shopNow().getTime())
    .sort((left, right) => lockWeight(right) - lockWeight(left) || right.until.localeCompare(left.until));
const lockPlace = (lock: LoginLock) => lock.everywhere ? "везде" : lock.sign_in === false ? "" : lock.new_devices ? "на новых устройствах"
  : `на ${countLabel(lock.devices ?? 1, ["устройстве", "устройствах", "устройствах"])}`;
/** «PIN — до 14:32 (на новых устройствах); подтверждение паролем или PIN — до 14:05». */
const lockList = (locks: LoginLock[]) => locks.map((lock) => {
  const place = lockPlace(lock);
  return `${lock.what} — до ${lockTime(lock.until)}${place && ` (${place})`}`;
}).join("; ");
/** In two lines «до 14:32», «23.12 14:32» and «· ещё 1» stay whole; search and Excel keep the plain text. */
const wrapAtWords = (text: string) => text.replace(/ (?=\d)/g, NBSP).replace("· ", `·${NBSP}`);
/** The PIN column: a PIN does not open the ERP for administrators. */
const pinState = (user: Employee) => user.pin_sign_in === false ? "не нужен" : user.pin_set ? "задан" : "не задан";
const sameName = (left: string, right: string) => left.trim().toLocaleLowerCase("ru").replace(/ё/g, "е").replace(/\s+/g, " ")
  === right.trim().toLocaleLowerCase("ru").replace(/ё/g, "е").replace(/\s+/g, " ");
/** The form holds something not saved yet: closing it asks first (ADMIN-11). */
const draftChanged = (draft: Draft, initial: Draft) => (Object.keys(draft) as (keyof Draft)[]).some((key) => (draft[key] ?? "") !== (initial[key] ?? ""));
/** Tooltips that keep the two things apart: the access level drives permissions, the position is a personnel fact. */
const LEVEL_HINT = "что сотрудник может открывать и править в ERP; должность — в блоке «Кадры»";
const LEVEL_LOCKED_HINT = "Уровень «Суперадминистратор» выдаёт и снимает только суперадминистратор";
const SECRETS_LOCKED_HINT = "меняет суперадминистратор";
const SITE_HINT = "ЦАР / ЖУК — площадка, на которой работает сотрудник; пусто — все площадки";
const SHOP_WORKER_HINT = "Исполнитель операций в цеху: ему назначают задания производства";
const SITE_MASTER_HINT = "Руководит монтажниками площадки: они видны в его личной карточке";

/** «ФИО · отдел» for every employee; equal labels get the login, so a label always names one person. */
function personLabels(users: Employee[]): Map<string, string> {
  const base = users.map((user) => [user.id, user.department ? `${user.name} · ${user.department}` : user.name] as const);
  const count = new Map<string, number>();
  base.forEach(([, label]) => count.set(label, (count.get(label) ?? 0) + 1));
  return new Map(base.map(([id, label]) => {
    const login = users.find((user) => user.id === id)?.login ?? "";
    return [id, (count.get(label) ?? 0) > 1 ? `${label} · ${login}` : label];
  }));
}

/** Who can be chosen as the manager of `selfId`: switched-on people other than the employee and their own
 *  subordinates (direct or not), plus the manager already set. The server checks the same rule. */
function managerCandidates(users: Employee[], selfId: string | null, currentId: string | null): Employee[] {
  const managerOf = new Map(users.map((user) => [user.id, user.manager_id]));
  const reportsToSelf = (userId: string) => {
    const seen = new Set<string>();
    let current = managerOf.get(userId) ?? null;
    while (current && !seen.has(current)) {
      if (current === selfId) return true;
      seen.add(current);
      current = managerOf.get(current) ?? null;
    }
    return false;
  };
  return users.filter((user) => user.id === currentId || (user.active && user.id !== selfId && !(selfId && reportsToSelf(user.id))));
}

export function StaffPage({ openCard, openUserId }: {
  /** «Карточка» в строке: личная карточка сотрудника. */
  openCard?: (id: string) => void;
  /** Открыть форму правки этого сотрудника сразу (кнопка «Редактировать» на его карточке). */
  openUserId?: string | null;
} = {}) {
  const [data, setData] = useState<StaffDirectory | null>(null);
  const [editing, setEditing] = useState<{ id: string | null; draft: Draft; initial: Draft } | null>(null);
  const [departments, setDepartments] = useState("");
  const [renameSource, setRenameSource] = useState("");
  const [renameTarget, setRenameTarget] = useState("");
  const [headDepartment, setHeadDepartment] = useState("");
  const [headText, setHeadText] = useState("");
  const [busy, setBusy] = useState(false);
  const [showOff, setShowOff] = useState(false);
  const [error, setError] = useState("");
  // A refusal of the employee form is shown inside its window: the page banner sits under the overlay (ADM-01).
  const [formError, setFormError] = useState("");
  const [notice, setNotice] = useState("");
  const [credentials, setCredentials] = useState<Credentials | null>(null);
  // Whose level the session holds: only a superadministrator may give or take the two full levels. Unknown = not.
  const [actorLevel, setActorLevel] = useState("");

  // The password and PIN are cleared by the clock (2 min) and on leaving the page; never written to any storage.
  useEffect(() => {
    if (!credentials) return;
    const timer = window.setTimeout(() => setCredentials(null), CREDENTIALS_MS);
    return () => window.clearTimeout(timer);
  }, [credentials]);

  const labels = useMemo(() => personLabels(data?.users ?? []), [data]);
  const heads = data?.department_heads ?? {};

  async function load() {
    const loaded = await staffApi.directory();
    setData(loaded);
    setDepartments(loaded.departments.join("\n"));
    return loaded;
  }

  useEffect(() => {
    identityApi.me().then((principal) => setActorLevel(principal.access_level ?? "")).catch(() => setActorLevel(""));
    load()
      .then((loaded) => {
        const user = openUserId ? loaded.users.find((item) => item.id === openUserId) : undefined;
        if (user) startEdit(user, loaded.users);
      })
      .catch((reason) => setError(errorText(reason, "Не удалось загрузить справочник сотрудников")));
  }, []);
  // The form sits under the table: a person sent here from the card must see it, not the top of a long list.
  useEffect(() => {
    if (openUserId && editing?.id === openUserId) document.getElementById("staff-edit-form")?.scrollIntoView?.({ block: "start" });
  }, [openUserId, editing?.id]);

  async function run(operation: () => Promise<string>, inForm = false) {
    if (busy) return;
    setBusy(true);
    setError("");
    setFormError("");
    setNotice("");
    try {
      setNotice(await operation());
    } catch (reason) {
      (inForm ? setFormError : setError)(errorText(reason, "Ошибка"));
    } finally {
      setBusy(false);
    }
  }

  const saveEmployee = () => run(async () => {
    if (!editing) return "";
    const { id, draft } = editing;
    if (draft.managerText.trim() && !draft.manager_id) throw new Error(`Руководитель «${draft.managerText.trim()}» не найден — выберите из списка`);
    const personnel = {
      personnel_number: draft.personnel_number, job_title: draft.job_title, qualification: draft.qualification,
      job_since: draft.job_since || null, manager_id: draft.manager_id,
    };
    const problem = draftProblem(draft);
    if (problem) throw new Error(problem);
    if (id === null) {
      // Namesakes are allowed, but two equal names in the list and on the PIN screen confuse people (ADMIN-17).
      const namesakes = (data?.users ?? []).filter((user) => user.name && sameName(user.name, draft.name));
      if (namesakes.length && !window.confirm(`Сотрудник «${namesakes[0].name}» уже есть (${namesakes.map((user) => user.department || "без отдела").join(", ")}). Завести ещё одного с тем же ФИО?`)) return "";
      // A blank password is generated by the server and comes back once (ADM-02): shown at once, before any reload.
      const created = await staffApi.create({
        login: draft.login, email: draft.email, name: draft.name, department: draft.department,
        access_level: draft.access_level, site: draft.site, password: draft.password, pin: draft.pin,
        shop_worker: draft.shop_worker, site_master: draft.site_master, ...personnel,
      });
      const { user, pin, generated_password: generated } = created as typeof created & { generated_password?: string | null };
      setCredentials({ name: user.name, login: user.login, password: generated || null, pin });
      setEditing(null);
      // A failed reload is its own message and never hides the credentials above.
      try {
        await load();
      } catch (reason) {
        setError(`Сотрудник ${user.name} заведён, но список не обновился: ${errorText(reason, "ошибка")}. Обновите страницу.`);
      }
      return "";
    }
    // A switch the owner did not touch is not sent: the server keeps the stored flag (KEEP), so one that still follows
    // the old role rule moves with a new site or department.
    const stored = data?.users.find((item) => item.id === id);
    const flags = {
      ...(draft.shop_worker !== stored?.shop_worker ? { shop_worker: draft.shop_worker } : {}),
      ...(draft.site_master !== stored?.site_master ? { site_master: draft.site_master } : {}),
    };
    const { user } = await staffApi.update(id, {
      name: draft.name, department: draft.department, access_level: draft.access_level, site: draft.site,
      active: draft.active, password: draft.password || null, pin: draft.pin.trim() || null, ...flags, ...personnel,
    });
    setEditing(null);
    await load();
    const parts = [`Сохранено: ${user.name}`];
    if (draft.pin.trim()) parts.push("PIN назначен");
    if (draft.password) parts.push("пароль сменён");
    if (draft.pin.trim() || draft.password) parts.push("прежние входы закрыты");
    return parts.join(", ");
  }, true);

  /** «Сбросить разрешительный ПИН»: администратор только очищает его (в журнал); новый сотрудник задаёт сам. */
  const approvalPinReset = (user: Employee) => {
    setData((current) => current && { ...current, users: current.users.map((item) => item.id === user.id ? { ...item, approval_pin_set: false, approval_pin_set_at: null } : item) });
  };

  /** «Снять блокировку входа»: сотрудник снова входит по паролю и PIN раньше срока (в журнал). */
  const releaseLock = (user: Employee) => {
    if (!window.confirm(`Снять блокировку входа сотрудника ${user.name}? Закрыто после неверных попыток: ${lockList(locksNow(user))}.`)) return;
    void run(async () => {
      await staffApi.releaseLoginLock(user.id);
      setData((current) => current && { ...current, users: current.users.map((item) => item.id === user.id ? { ...item, login_locked_until: null, login_locks: [] } : item) });
      return `Блокировка входа снята: ${user.name}`;
    });
  };

  /** «Снять все блокировки входа»: устройства (адреса) не привязаны к сотруднику — снимаются разом, с учётками. */
  const releaseAllLocks = () => {
    if (!window.confirm("Снять все блокировки входа — у сотрудников и у устройств с неверными попытками?")) return;
    void run(async () => {
      await staffApi.releaseAllLoginLocks();
      await load();
      return "Все блокировки входа сняты";
    });
  };

  const remove = (user: Employee) => {
    if (!window.confirm(`Удалить сотрудника ${user.name}? Если за ним есть операции, выдачи или другие записи, он будет отключён и скрыт, история останется.`)) return;
    void run(async () => {
      const { deleted } = await staffApi.remove(user.id);
      if (editing?.id === user.id) setEditing(null);
      await load();
      return deleted ? `Сотрудник ${user.name} удалён` : `Сотрудник ${user.name} отключён и скрыт: за ним есть история работы`;
    });
  };

  /** «Включить вход»: a switched-off employee signs in again; every other field is sent as stored. */
  const enable = (listed: Employee) => run(async () => {
    // The row may be stale: re-read the employee and send the fresh values with the switch on (the PUT has no version).
    const user = (await load()).users.find((item) => item.id === listed.id);
    if (!user) throw new Error("Сотрудник не найден — обновите страницу");
    await staffApi.update(user.id, {
      name: user.name, department: user.department, access_level: user.access_level, site: user.site, active: true,
      personnel_number: user.personnel_number, job_title: user.job_title, qualification: user.qualification,
      job_since: user.job_since || null, manager_id: user.manager_id,
    });
    await load();
    return `Вход включён: ${user.name}`;
  });

  const saveDepartments = () => run(async () => {
    const saved = await staffApi.saveDepartments(departments.split(/\r?\n/));
    setData((current) => current && { ...current, departments: saved.departments });
    setDepartments(saved.departments.join("\n"));
    return "Список отделов сохранён";
  });

  const rename = () => run(async () => {
    const result = await staffApi.renameDepartment(renameSource, renameTarget);
    setRenameSource("");
    setRenameTarget("");
    await load();
    return `Отдел переименован, сотрудников перенесено: ${result.users}`;
  });

  const headCandidates = (data?.users ?? []).filter((user) => user.active || user.id === heads[headDepartment]);
  const headIdByLabel = new Map(headCandidates.map((user) => [labels.get(user.id) ?? user.name, user.id]));

  function pickHeadDepartment(name: string) {
    setHeadDepartment(name);
    const head = heads[name];
    setHeadText(head ? labels.get(head) ?? "" : "");
  }

  const saveHead = () => run(async () => {
    const text = headText.trim();
    const headId = text ? headIdByLabel.get(text) ?? null : null;
    if (text && !headId) throw new Error(`Сотрудник «${text}» не найден — выберите из списка`);
    const department = headDepartment;
    const result = await staffApi.setDepartmentHead(department, headId);
    setData((current) => current && { ...current, departments: result.departments, department_heads: result.department_heads });
    const name = data?.users.find((user) => user.id === headId)?.name;
    return name ? `Руководитель отдела «${department}» — ${name}` : `У отдела «${department}» больше нет руководителя`;
  });

  /** `users` — the list just loaded, when the form opens before `data` reaches the render (sent from the card). */
  function startEdit(user: Employee, users?: Employee[]) {
    const { pin_set: _pinSet, pin_sign_in: _pinSignIn, approval_pin_set: _approval, approval_pin_set_at: _approvalAt, role: _role, access_level_label: _levelLabel, login_locked_until: _locked, login_locks: _locks, ...fields } = user;
    const names = users ? personLabels(users) : labels;
    const managerText = user.manager_id ? names.get(user.manager_id) ?? "" : "";
    const draft: Draft = { ...fields, password: "", pin: "", managerText };
    setEditing({ id: user.id, draft, initial: draft });
  }

  const levelLabel = (user: Employee) => data?.levels.find((level) => level.key === user.access_level)?.label ?? user.access_level_label ?? user.access_level;
  const nameOf = (id: string | undefined) => data?.users.find((user) => user.id === id)?.name ?? "";
  const offCount = data?.users.filter((user) => !user.active).length ?? 0;
  const anyPersonnelNumber = (data?.users ?? []).some((user) => user.personnel_number);
  /** «Вход»: what is closed, in words. Red — no device is left to sign in on with that secret; amber — there is one. Of
   *  several the most, and how many more: all of them are in the tooltip and in the question before lifting. */
  const entryState = (user: Employee): { text: string; tone: "neutral" | "success" | "warning" | "danger" } => {
    if (!user.active) return { text: "отключён", tone: "neutral" };
    const locks = locksNow(user);
    if (!locks.length) return { text: "активен", tone: "success" };
    const [most, ...more] = locks;
    const word = most.everywhere ? "закрыт" : most.sign_in === false ? "закрыто подтверждение"
      : most.new_devices ? "закрыт для новых устройств" : `закрыт ${lockPlace(most)}`;
    return { text: `${word} до ${lockTime(most.until)}${more.length ? ` · ещё ${more.length}` : ""}`, tone: most.everywhere ? "danger" : "warning" };
  };
  const shown = data?.users.filter((user) => showOff || user.active) ?? [];
  const columns: DataColumn<Employee>[] = [
    // Long names and positions wrap instead of pushing «Вход» and «⋯» off the screen (ADMIN-05).
    { key: "name", title: "ФИО", value: (user) => user.name, wrap: true, maxWidth: 260, render: (user) => <strong>{user.name}</strong> },
    // Nobody has a personnel number yet (ADMIN-05): no column of dashes; it comes back with the first number.
    ...(anyPersonnelNumber ? [{ key: "tab", title: "Таб. №", value: (user: Employee) => user.personnel_number, render: (user: Employee) => <span className="tab-no">{user.personnel_number || "—"}</span> }] : []),
    {
      key: "job", title: "Должность", value: (user) => `${user.job_title} ${user.qualification}`.trim(), wrap: true, maxWidth: 220,
      render: (user) => <>{user.job_title || "—"}{user.qualification && <small>{user.qualification}</small>}</>,
    },
    { key: "login", title: "Логин", value: (user) => user.login },
    // The e-mail is a second login, rarely looked at: in «Колонки» and Excel, so «Вход» and «⋯» fit 1366 px (ADMIN-05).
    { key: "email", title: "E-mail", value: (user) => user.email, hidden: true, export: true },
    { key: "department", title: "Отдел", value: (user) => user.department, filter: true, wrap: true, maxWidth: 220 },
    { key: "site", title: "Площадка", value: (user) => user.site || "все", filter: true },
    { key: "level", title: "Доступ", hint: LEVEL_HINT, value: (user) => levelLabel(user), filter: true, wrap: true, maxWidth: 220 },
    // ADMIN-06: who has no PIN cannot sign in on the ТСД.
    { key: "pin", title: "PIN", value: pinState, filter: true,
      render: (user) => <StatusChip tone={user.pin_sign_in === false ? "neutral" : user.pin_set ? "success" : "warning"}
        title={user.pin_sign_in === false ? "Администраторы входят только по логину и паролю" : undefined}>{pinState(user)}</StatusChip> },
    {
      key: "active", title: "Вход", value: (user) => entryState(user).text, filter: true, wrap: true, maxWidth: 360,
      render: (user) => {
        const { text, tone } = entryState(user);
        const locks = user.active ? locksNow(user) : [];
        return locks.length
          ? <StatusChip className="staff-lock" tone={tone} title={`Неверные попытки входа: ${lockList(locks)}. «⋯» → «Снять блокировку входа»`}>{wrapAtWords(text)}</StatusChip>
          : <StatusChip tone={tone}>{text}</StatusChip>;
      },
    },
    {
      key: "actions", title: "", width: 44, value: () => "",
      render: (user) => <RowActionMenu label={`Действия: ${user.name}`} disabled={busy} items={[
        ...(openCard ? [{ label: "Открыть карточку", run: () => openCard(user.id) }] : []),
        { label: "Править", run: () => startEdit(user) },
        ...(locksNow(user).length ? [{ label: "Снять блокировку входа", run: () => releaseLock(user) }] : []),
        // A switched-off employee cannot be erased again (the server refuses): the row offers to switch the sign-in on.
        user.active ? { label: "Удалить", danger: true, run: () => remove(user) } : { label: "Включить вход", run: () => void enable(user) },
      ]} />,
    },
  ];
  /** Esc, «×» and «Отмена» on a filled form ask before the input is dropped (ADMIN-11). */
  function closeForm() {
    setFormError("");
    if (editing && draftChanged(editing.draft, editing.initial) && !window.confirm("Закрыть без сохранения? Введённое в форме пропадёт.")) return;
    setEditing(null);
  }
  const headButton = headText.trim() || !heads[headDepartment] ? "Назначить руководителя" : "Снять руководителя";

  return <section className="page staff-page">
    <header className="page-head"><h1>Сотрудники</h1><span className="page-count">{shown.length}</span>
      {offCount > 0 && <label className="check-inline"><input type="checkbox" checked={showOff} onChange={(event) => setShowOff(event.target.checked)} /> Показать отключённых ({offCount})</label>}
      {data && !editing && <div className="page-actions"><button className="primary" onClick={() => setEditing({ id: null, draft: { ...EMPTY_DRAFT }, initial: EMPTY_DRAFT })}>+ Сотрудник</button></div>}</header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {credentials && <div className="success-banner staff-credentials" role="status">
      <span>Сотрудник {credentials.name} заведён, вход — {credentials.login}, {credentials.password ? `пароль — ${credentials.password}` : "пароль — тот, что вы задали"}{credentials.pin ? `; PIN для ТСД — ${credentials.pin}` : ""} (запишите, больше не покажем)</span>
      <button type="button" className="secondary small" onClick={() => {
        const lines = [`Логин: ${credentials.login}`, credentials.password ? `Пароль: ${credentials.password}` : "", credentials.pin ? `PIN для ТСД: ${credentials.pin}` : ""].filter(Boolean).join("\n");
        void navigator.clipboard?.writeText(lines).then(() => { setCredentials(null); setNotice("Данные для входа скопированы и скрыты"); }, () => setError("Не удалось скопировать — выделите текст и скопируйте вручную."));
      }}>Скопировать</button>
      <button type="button" className="secondary small" onClick={() => setCredentials(null)}>Скрыть</button>
    </div>}
    {notice && <div className="success-banner">{notice}</div>}
    {(data?.locked_devices ?? 0) > 0 && <div className="warning-inline staff-locks" role="status">
      Вход закрыт с устройств после неверных попыток: {data?.locked_devices}.{" "}
      <button className="secondary small" disabled={busy} onClick={releaseAllLocks}>Снять все блокировки входа</button>
    </div>}
    {data && <>
      <DataTable label="Сотрудники" rows={shown} columns={columns} rowKey={(user) => user.id} storageKey="staff-directory"
        exportName="Сотрудники" searchPlaceholder="ФИО, логин, отдел"
        rowClassName={(user) => user.active ? "" : "muted"}
        rowTitle={(user) => openCard ? `Открыть карточку: ${user.name}` : `Править: ${user.name}`}
        onRowClick={(user) => openCard ? openCard(user.id) : startEdit(user)} />
      {editing && <EmployeeForm error={formError} data={data} labels={labels} editing={editing} actorIsSuperadmin={actorLevel === "superadmin"} busy={busy} onChange={(draft) => setEditing({ ...editing, draft })} onSave={() => void saveEmployee()} onCancel={closeForm} onApprovalPinReset={approvalPinReset} />}
      <article className="panel staff-departments">
        <h2>Отделы</h2>
        <div className="staff-dep-body">
        <div className="staff-dep-heads">
          <h3>Руководители отделов</h3>
          <div className="table-wrap"><table aria-label="Руководители отделов">
            <thead><tr><th>Отдел</th><th>Руководитель</th></tr></thead>
            <tbody>
              {data.departments.map((name) => <tr key={name} className={name === headDepartment ? "clickable selected" : "clickable"} onClick={() => pickHeadDepartment(name)}>
                <td>{name}</td><td>{nameOf(heads[name]) || "—"}</td>
              </tr>)}
              {data.departments.length === 0 && <tr><td colSpan={2} className="muted">Отделов пока нет — впишите их справа</td></tr>}
            </tbody>
          </table></div>
          <div className="staff-dep-rename">
            <select aria-label="Отдел для руководителя" value={headDepartment} onChange={(event) => pickHeadDepartment(event.target.value)}>
              <option value="">Отдел…</option>
              {data.departments.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
            <SuggestInput aria-label="Руководитель отдела" placeholder="ФИО руководителя" options={[...headIdByLabel.keys()]} value={headText} onChange={setHeadText} />
            <button className="secondary" disabled={busy || !headDepartment || (!headText.trim() && !heads[headDepartment])} onClick={() => void saveHead()}>{headButton}</button>
          </div>
        </div>
        <div className="staff-dep-list">
          <h3>Список отделов</h3>
          <textarea aria-label="Список отделов" rows={Math.min(Math.max(data.departments.length + 1, 4), 14)} value={departments} onChange={(event) => setDepartments(event.target.value)} />
          <small className="muted">По одному на строку. Отдел, который у кого-то проставлен, из списка не уйдёт — переименуйте его.</small>
          <div><button className="primary" disabled={busy} onClick={() => void saveDepartments()}>Сохранить отделы</button></div>
          <div className="staff-dep-rename">
            <select aria-label="Переименовать отдел" value={renameSource} onChange={(event) => setRenameSource(event.target.value)}>
              <option value="">Переименовать отдел…</option>
              {data.departments.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
            <input aria-label="Новое название отдела" placeholder="Новое название" value={renameTarget} onChange={(event) => setRenameTarget(event.target.value)} />
            <button className="secondary" disabled={busy || !renameSource || !renameTarget.trim()} onClick={() => void rename()}>Переименовать</button>
          </div>
        </div>
        </div>
      </article>
    </>}
  </section>;
}

function EmployeeForm({ error, data, labels, editing, actorIsSuperadmin, busy, onChange, onSave, onCancel, onApprovalPinReset }: {
  /** The server's refusal of the last save, shown above the buttons. */
  error: string;
  data: StaffDirectory;
  labels: Map<string, string>;
  /** The session is a superadministrator: the only level that may give or take «Суперадминистратор». */
  actorIsSuperadmin: boolean;
  editing: { id: string | null; draft: Draft; initial: Draft };
  busy: boolean;
  onChange: (draft: Draft) => void;
  onSave: () => void;
  onCancel: () => void;
  onApprovalPinReset: (user: Employee) => void;
}) {
  const { id, draft } = editing;
  const stored = id === null ? undefined : data.users.find((user) => user.id === id);
  const creating = id === null;
  const problem = draftProblem(draft);
  const set = (field: keyof Draft, value: string | boolean | null) => onChange({ ...draft, [field]: value });
  // The department of this person stays selectable even when it is not in the list (a role-like old value).
  const departments = draft.department && !data.departments.includes(draft.department)
    ? [draft.department, ...data.departments]
    : data.departments;
  const managers = managerCandidates(data.users, id, draft.manager_id);
  const managerIdByLabel = new Map(managers.map((user) => [labels.get(user.id) ?? user.name, user.id]));
  // A holder of a full level cannot be moved by an administrator; the full options are shut for everyone but a superadmin.
  const storedLevel = stored?.access_level;
  const levelLocked = !actorIsSuperadmin && data.levels.some((level) => level.full && level.key === storedLevel);
  // An administrator has no PIN sign-in: a new one gets no PIN by itself.
  const passwordOnly = stored?.pin_sign_in === false || data.levels.some((level) => level.full && level.key === draft.access_level);
  const setManager = (text: string) => onChange({ ...draft, managerText: text, manager_id: managerIdByLabel.get(text.trim()) ?? null });
  return <PageWindow label={creating ? "Новый сотрудник" : "Правка сотрудника"} size="l" close={onCancel}><div className="panel" id="staff-edit-form">
    <h2>{creating ? "Новый сотрудник" : `Правка: ${draft.name}`}</h2>
    <section className="staff-form-block" aria-labelledby="staff-form-hr">
      <h3 id="staff-form-hr">Кадры</h3>
      <div className="form-grid staff-form">
        <label className="pair">ФИО<input aria-label="ФИО" value={draft.name} onChange={(event) => set("name", event.target.value)} /></label>
        <label>Должность<input aria-label="Должность" value={draft.job_title} onChange={(event) => set("job_title", event.target.value)} /></label>
        <label>Категория / квалификация<input aria-label="Категория / квалификация" value={draft.qualification} onChange={(event) => set("qualification", event.target.value)} /></label>
        <label>Отдел<select aria-label="Отдел" value={draft.department} onChange={(event) => set("department", event.target.value)}>
          <option value="">—</option>
          {departments.map((name) => <option key={name} value={name}>{name}</option>)}
        </select></label>
        <label>Руководитель<SuggestInput aria-label="Руководитель" placeholder="ФИО, пусто — не назначен" options={[...managerIdByLabel.keys()]} value={draft.managerText} onChange={setManager} /></label>
        <label>Табельный номер<input aria-label="Табельный номер" placeholder="например, FRX-0017" maxLength={32} value={draft.personnel_number} onChange={(event) => set("personnel_number", event.target.value)} /></label>
        <label>В должности с<input aria-label="В должности с" type="date" value={draft.job_since ?? ""} onChange={(event) => set("job_since", event.target.value || null)} /></label>
      </div>
    </section>
    <section className="staff-form-block" aria-labelledby="staff-form-access">
      <h3 id="staff-form-access">Доступ в ERP</h3>
      <div className="form-grid staff-form">
        {creating && <>
          <label className="pair">E-mail<input aria-label="E-mail" type="email" placeholder="пусто — сгенерируем из ФИО" value={draft.email} onChange={(event) => set("email", event.target.value)} /></label>
          <label>Логин<input aria-label="Логин" placeholder="пусто — e-mail или фамилия" value={draft.login} onChange={(event) => set("login", event.target.value)} /></label>
        </>}
        <label title={levelLocked ? LEVEL_LOCKED_HINT : LEVEL_HINT}>Уровень доступа<select aria-label="Уровень доступа" value={draft.access_level} disabled={levelLocked} onChange={(event) => set("access_level", event.target.value)}>
          {data.levels.map((level) => {
            const closed = level.full && !actorIsSuperadmin;
            return <option key={level.key} value={level.key} disabled={closed} title={closed ? LEVEL_LOCKED_HINT : undefined}>{level.label}</option>;
          })}
        </select></label>
        <label title={SITE_HINT}>Площадка<select aria-label="Площадка" value={draft.site} onChange={(event) => set("site", event.target.value)}>
          <option value="">все площадки</option>
          {data.sites.map((site) => <option key={site.code} value={site.code}>{site.code} · {site.city}</option>)}
        </select></label>
        <label>{creating ? "Пароль" : "Новый пароль"}<input aria-label={creating ? "Пароль" : "Новый пароль"} type="password" autoComplete="new-password" disabled={levelLocked} placeholder={levelLocked ? SECRETS_LOCKED_HINT : creating ? "8–128 символов; пусто — создадим и покажем" : "пусто — не менять"} value={draft.password} onChange={(event) => set("password", event.target.value)} /></label>
        <label className={creating ? "pair" : undefined}>{creating ? "PIN" : "Новый PIN"}<input aria-label={creating ? "PIN" : "Новый PIN"} inputMode="numeric" autoComplete="off" maxLength={8} disabled={levelLocked} placeholder={levelLocked ? SECRETS_LOCKED_HINT : passwordOnly ? "не нужен: вход только по паролю" : creating ? "6–8 цифр, пусто — сгенерируем и покажем" : "пусто — не менять"} value={draft.pin} onChange={(event) => set("pin", event.target.value)} /></label>
        {stored && <ApprovalPinReset user={stored} onReset={onApprovalPinReset} />}
        <div className="staff-flags">
          <label className="staff-switch" title={SHOP_WORKER_HINT}><input type="checkbox" role="switch" aria-label="Монтажник (работает в цеху)" checked={draft.shop_worker} onChange={(event) => set("shop_worker", event.target.checked)} /><span>Монтажник (работает в цеху)</span></label>
          <label className="staff-switch" title={SITE_MASTER_HINT}><input type="checkbox" role="switch" aria-label="Мастер площадки" checked={draft.site_master} onChange={(event) => set("site_master", event.target.checked)} /><span>Мастер площадки</span></label>
          {!creating && <label className="staff-switch"><input aria-label="Вход разрешён" type="checkbox" role="switch" checked={draft.active} onChange={(event) => set("active", event.target.checked)} /><span>Вход разрешён</span></label>}
        </div>
      </div>
    </section>
    {error && <div className="error-banner staff-form-error" role="alert">{error}</div>}
    <div className="form-actions staff-form-actions">
      {problem && <p className="staff-form-hint" role="status">{problem}</p>}
      <button className="primary" disabled={busy || Boolean(problem)} onClick={onSave}>{creating ? "Завести сотрудника" : "Сохранить сотрудника"}</button>{" "}
      <button className="secondary" onClick={onCancel}>Отмена</button>
    </div>
  </div></PageWindow>;
}

/** «Разрешительный ПИН» сотрудника в форме правки: задан ли и с какого момента; администратор может только сбросить его
 *  (ПИН задаёт сам сотрудник в своей карточке, администратор его не видит). */
function ApprovalPinReset({ user, onReset }: { user: Employee; onReset: (user: Employee) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function reset() {
    if (busy || !window.confirm(`Сбросить разрешительный ПИН сотрудника ${user.name}? Новый он задаст сам в своей карточке.`)) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await staffApi.resetApprovalPin(user.id);
      onReset(user);
      setNotice("Разрешительный ПИН сброшен");
    } catch (reason) {
      setError(errorText(reason, "Разрешительный ПИН не сброшен"));
    } finally {
      setBusy(false);
    }
  }
  return <div className="staff-approval-pin" role="group" aria-label="Разрешительный ПИН">
    <strong>Разрешительный ПИН</strong>
    {user.approval_pin_set
      ? <span><span className="tone-ok">задан</span>{user.approval_pin_set_at && <span className="muted"> · с {formatDate(user.approval_pin_set_at)}</span>}</span>
      : <span className="muted">не задан — сотрудник задаёт его сам в своей карточке</span>}
    {user.approval_pin_set && <button type="button" className="secondary small" disabled={busy} onClick={() => void reset()}>Сбросить разрешительный ПИН</button>}
    {notice && <span className="tone-ok" role="status">{notice}</span>}
    {error && <span className="error-banner" role="alert">{error}</span>}
  </div>;
}
