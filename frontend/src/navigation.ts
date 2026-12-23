import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { AccessMode, Principal } from "./api";
import { hasUnsaved } from "./EditSection";

/* NAV-1: the portal is four blocks you drill into, as in SUPPLYMAP (PortalApp.html HOME_BLOCKS_, labels
   from Portal.gs PORTAL_SECTIONS_). The home screen shows the blocks as tiles, a block shows its section
   cards, and the sidebar groups the same sections in the same order — one list feeds all three. */

export type Section =
  | "cabinet" | "card"
  | "projects" | "techcards" | "tctemplates" | "references" | "production" | "myops" | "quality" | "registry"
  | "newrequest" | "myrequests" | "requests" | "procurement" | "purchasingrefs" | "primarydocs"
  | "receiving" | "stock" | "kitting" | "intake" | "customers"
  | "prodplan" | "staff" | "access" | "notifications" | "operations" | "equipmentsetup" | "machines" | "manualjobs";

export type NavCapabilities = { equipmentSetup?: boolean };

export type BlockId = "prod" | "supply" | "stock" | "mgmt" | "docs" | "refs" | "admin";

export interface NavItem {
  id: Section;
  label: string;
  /** Availability confirmed by the server for this exact authenticated principal. */
  capability?: keyof NavCapabilities;
  /** What the section is for — the line under the label on a section card. */
  sub?: string;
  permission?: string;
  /** Opens when any of these keys is granted (a section made of tabs with their own keys). */
  anyPermission?: string[];
  /** Also opens for these keys, which do not own the screen: «Доступы» neither names the screen under them nor
   *  moves their row. */
  alsoPermission?: string[];
  /** The `alsoPermission` keys open the screen for reading only, whatever their mode: «ОТК» on edit reads «Оборудование»
   *  (its analyser cards) but never edits or commands a machine (review of #999, 20.11.2026). */
  alsoReadOnly?: boolean;
  minimum?: AccessMode;
  /** superadmin / admin only, outside the matrix (backend require_full_access: «Доступы», «Сотрудники»). */
  fullAccessOnly?: boolean;
  block?: BlockId;
  /** A screen opened from another section, not a card or menu item of its own: SUPPLYMAP opens the ЭТК inside
   *  «Проекты» (hub 'tc'), so the menu highlights that section instead. */
  within?: Section;
  /** With `within`: still a menu item for a person to whom the `within` section is closed (their only way in). */
  menuWithoutParent?: boolean;
  /** A menu item that opens one tab of its section (`?section=…&tab=<tab>`): the sidebar shows the tabs of «Снабжение»
   *  as items of their own. */
  tab?: string;
}

/** The buyer's work in the order it is done (owner 28.10): each is a menu item of the «Снабжение» block and opens
 *  `?section=procurement&tab=<key>`; «stats» opens «Статистика» on its first inner tab. */
export const PROCUREMENT_TABS: ReadonlyArray<readonly [string, string, string]> = [
  ["today", "Сегодня", "что делать сегодня"],
  ["requests", "Заявки", "проверить и передать в закупку"],
  ["rfq", "Запросы КП", "запросы поставщикам"],
  ["buy", "Закупка", "заказы поставщикам"],
  ["orders", "Счета и поставки", "счета · оплата · приёмка"],
  ["stats", "Статистика", "очереди · весь лист · по поставщикам · показатели"],
];

/** The menu tab a `?tab=` value belongs to: «Статистика» holds its inner tabs; unknown or none → the default. */
export function procurementMenuTab(tab: string | null | undefined, readOnly: boolean): string {
  if (tab && PROCUREMENT_TABS.some(([key]) => key === tab)) return readOnly && tab === "today" ? "stats" : tab;
  if (tab && ["queues", "sheet", "suppliers", "kpi"].includes(tab)) return "stats";
  return readOnly ? "stats" : "today";
}

/** Unique React key of a menu item (several items share the section `procurement`). */
export const navKey = (item: NavItem) => (item.tab ? `${item.id}:${item.tab}` : item.id);

export const BLOCKS: Array<{ id: BlockId; title: string; sub: string }> = [
  { id: "prod", title: "Производство", sub: "проекты · планирование · задания" },
  // Приёмка sits in Склад: the storekeeper does incoming inspection, not the buyer (SUPPLYMAP, owner 26.07.2026).
  { id: "stock", title: "Склад", sub: "приёмка · остатки · выдача · отгрузка" },
  // «Снабжение» after «Склад» (RD5a, UX-проход 09.12): its eight items are one buyer's work; the shop reaches «Склад» first.
  { id: "supply", title: "Снабжение", sub: "оформить заявку · сегодня · заявки · запросы КП · закупка · счета и поставки · первичная документация · статистика" },
  { id: "mgmt", title: "Менеджмент", sub: "производственный план" },
  // Kept for old block URLs; hidden while empty. Purchasing documents now belong to «Снабжение» (owner 23.11).
  { id: "docs", title: "Документация", sub: "первичная документация" },
  // Reference books are not a production step (owner 29.09.2026): their own block, last in the menu.
  { id: "refs", title: "Справочники", sub: "база данных · шаблоны техкарт · закупка" },
  { id: "admin", title: "Администрирование", sub: "сотрудники · доступы · системный журнал" },
];

// Access levels (owner 04.10.2026): a card opens by its section key and nothing else — no role lists. superadmin / admin
// pass every card (backend `section_allowed`); the keys and minimums mirror backend level_migration.GATES.
// Array order = card order inside a block = sidebar order.
export const NAV: NavItem[] = [
  { id: "cabinet", label: "Главная" },
  // «Личная карточка» (owner concept 04.10): own card from the sidebar profile, someone else's from «Сотрудники»
  // (?section=card&user=<id>). No access key — own card is open to everyone, the backend gates other people's. Not a
  // menu item or a tile (`within`), and no menu highlight (the home screen is its parent).
  { id: "card", label: "Личная карточка", block: "mgmt", within: "cabinet" },
  // Производство
  // «Проекты» (SUPPLYMAP erptechmap): карточки наборов — состав, спецификация, снабжение, генератор, готовые ТК.
  { id: "projects", label: "Проекты", sub: "проекты · состав · спецификация · генератор", permission: "projects", block: "prod" },
  // Product cards with ETKs: in SUPPLYMAP they live inside «Проекты» (kit · generator · ready TCs). Here they are a
  // native screen of their own, so they sit next to «Проекты» instead of merging.
  // ID-3 (SUPPLYMAP PORTAL_SECTIONS_): each card has its own key and no role list — the matrix alone decides.
  // SUPPLYMAP has no «Техкарты проектов» card: the ЭТК opens from the project card (Portal.gs: «Проекты» =
  // состав · спецификация · генератор · готовые ТК). The screen stays, reached from «Проекты» and the plan.
  { id: "techcards", label: "Техкарты проектов", sub: "карточки изделий · сборка и выдача ЭТК", permission: "techcards", block: "prod", within: "projects" },
  // «База данных» (owner, 29.09.2026): «Справочник» and «Шаблоны техкарт» are tabs of one section. Each tab keeps
  // its access key, so the card opens on either; ?section=tctemplates still lands on the templates tab.
  { id: "references", label: "База данных", sub: "операции · оборудование · терминалы · коаксиал · провода · СПР.КАБ · соответствия", anyPermission: ["erpref", "erptctpl"],
    // ОТК (`quality`) входит сюда только на вкладку «Средства измерений» (ОТК-1, 27.11.2026): реестр СИ ушёл из «ОТК».
    alsoPermission: ["quality"], block: "refs" },
  { id: "tctemplates", label: "Шаблоны техкарт", sub: "карточки операций · шаги и оснастка", permission: "erptctpl", block: "refs", within: "references" },
  { id: "production", label: "Ресурсное планирование", sub: "назначение операторов · автоплан · график", permission: "production", block: "prod" },
  // «Наладка оборудования» живёт в карточке станка раздела «Оборудование» (владелец 19.11.2026): старая ссылка
  // ?section=equipmentsetup открывает «Оборудование»; пункт меню остаётся только тому, кому «Оборудование» закрыто.
  // Свой раздел «Доступов» — `eqsetup` (владелец 20.11.2026); сервер ещё подтверждает наладку (`capability`).
  { id: "equipmentsetup", label: "Наладка оборудования", sub: "станки · рецепты · пробные измерения", permission: "eqsetup", capability: "equipmentSetup", block: "prod", within: "machines", menuWithoutParent: true },
  // «Оборудование» (бывшие «Станки», владелец 19.11.2026): станки цеха с управлением из ERP и без, их наладка, принтеры и
  // приборы агентов; читают мастер и монтажник.
  // ОТК (`quality`) открывает его тоже: рабочее место ВАЦ — в карточке анализатора цепей (владелец 20.11.2026).
  { id: "machines", label: "Оборудование", sub: "станки цеха · приборы · наладка · состояние на станке", anyPermission: ["production", "myops"], alsoPermission: ["quality", "warehouse"], alsoReadOnly: true, block: "prod" },
  // «Задания» (`myops`) и «ОТК» (`quality`) — разделы матрицы со своими ключами (owner 04.10.2026), не часть `production`.
  // «ОТК»: очередь на проверку, брак цеха и ОТК; приёмку ведёт правка `quality`, решение по
  // браку — правка `production` (экран сам прячет то, что не открыто).
  { id: "myops", label: "Задания", sub: "мои операции", permission: "myops", block: "prod" },
  { id: "quality", label: "ОТК", sub: "очередь на проверку · брак · методики", permission: "quality", block: "prod" },
  // «Реестр изделий» (владелец 02.12.2026: «где хранилище всех сборок с их заводскими номерами»): строка на изделие —
  // заводской номер, КСВН, решение ОТК, паспорт, коробка, ГП. Только чтение: просмотр «Производства» или «ОТК».
  { id: "registry", label: "Реестр изделий", sub: "заводские номера · КСВН · решения ОТК · паспорта", anyPermission: ["production", "quality"], block: "prod" },
  // Снабжение. «Оформить заявку» is a section of its own (SUPPLYMAP Portal.gs PORTAL_SECTIONS_, owner 27.08.2026).
  // NAV-SECTIONS: «Мои заявки» and «Заявки» keep their access keys but are no menu items since Витя's edits 2–3
  // (owner-approved 23.10): «Мои заявки» open from the personal card, the «Заявки» register from the «Заявки» tab of
  // «Снабжение». A level without «Снабжение» still finds «Заявки» in the menu (`visibleBlocks`).
  { id: "newrequest", label: "Оформить заявку", sub: "вручную · из Excel · из расчёта", permission: "newrequest", minimum: "edit", block: "supply" },
  { id: "myrequests", label: "Мои заявки", sub: "мои позиции и на каком они этапе", permission: "myrequests", block: "supply", within: "card" },
  { id: "requests", label: "Заявки", sub: "проверить и передать в закупку", permission: "requests", block: "supply", within: "procurement", menuWithoutParent: true },
  // «Снабжение» — the former «Лист закупки» (Витя's edit 4): the buyer's daily work plus «Статистика». Its reference
  // books moved to «Справочники → Закупка»; «Первичная документация» is back in «Снабжение» (owner 23.11, same key).
  { id: "procurement", label: "Снабжение", sub: "сегодня · заявки · запросы КП · счета и поставки · статистика", permission: "procurement", block: "supply" },
  { id: "primarydocs", label: "Первичная документация", sub: "УПД · счета Kaiten · цепочка документов · поиск по документам", permission: "procurement", block: "supply" },
  // Склад
  { id: "receiving", label: "Приёмка", sub: "входной контроль и оприходование", permission: "receiving", block: "stock" },
  { id: "stock", label: "Склад", sub: "остатки · внести · переместить · оборудование", permission: "warehouse", block: "stock" },
  // One section «Комплектация и выдача» (owner 08.12.2026): picking and handing out are one board. Every action keeps its own
  // key: picking (reserve) is `fulfillment`, handing out and returns (write-off) are `handout` (NAV-SECTIONS).
  { id: "kitting", label: "Комплектация и выдача", sub: "набрать · выдать в цех", anyPermission: ["fulfillment", "handout"], block: "stock" },
  // «Приёмка с производства» (владелец 14.10, 29.10): всё, что в работе, — принять, упаковать, отгрузить; экран «Отгрузка»
  // убран, `?section=shipping` ведёт сюда (SECTION_ALIASES). «Отгрузка» (менеджер) и «Отгрузка — склад» (кладовщик) — два
  // ключа матрицы, одна карточка: список читает любой из них.
  { id: "intake", label: "Приёмка с производства", sub: "принять · упаковать · отгрузить", anyPermission: ["shipping", "shipping_goods"], block: "stock" },
  // Менеджмент
  { id: "prodplan", label: "Производственный план", sub: "все проекты · блокеры · комплектующие · сроки", permission: "production", block: "mgmt" },
  // «Сотрудники» и «Доступы»: только superadmin / admin, вне матрицы (backend staffdir_principal, access_admin_principal).
  { id: "staff", label: "Сотрудники", sub: "справочник, уровни, отделы", fullAccessOnly: true, block: "admin" },
  { id: "access", label: "Доступы", sub: "уровни × разделы · исключения по сотрудникам", fullAccessOnly: true, block: "admin" },
  { id: "notifications", label: "Уведомления", sub: "мои события", block: "mgmt", within: "cabinet" },
  { id: "operations", label: "Системный журнал", sub: "аудит и очередь событий", permission: "operations", block: "admin" },
  // Справочники: after «База данных» above
  { id: "purchasingrefs", label: "Закупка", sub: "поставщики · номенклатура · каталог закупок · настройки", permission: "procurement", block: "refs" },
  // «Заказчики» отгрузки: был кнопкой в шапке «Приёмки с производства» (23.12.2026) — те же два ключа, что у неё.
  { id: "customers", label: "Заказчики", sub: "адреса · получатели · транспортные компании", anyPermission: ["shipping", "shipping_goods"], block: "refs" },
];

/** Tabs that left «Снабжение» (Витя's edit 4): an old `?section=procurement&tab=<tab>` link — a bookmark, «Сегодня»,
 *  the global search — opens the tab in its new section. The one table of these moves. */
export const MOVED_TABS: Readonly<Record<string, Readonly<Record<string, Section>>>> = {
  procurement: {
    directory: "purchasingrefs", items: "purchasingrefs", catalog: "purchasingrefs", settings: "purchasingrefs",
    upd: "primarydocs", invoices: "primarydocs", chain: "primarydocs", docsearch: "primarydocs",
  },
  // «ОТК → ВАЦ — рабочее место» — карточка прибора в «Оборудовании» (владелец 20.11.2026): `&tab=vna` открывает её там.
  quality: { vna: "machines", instruments: "references" },
};

/** The tab a moved link opens in its new section, when the old tab name is not the new one: «ОТК → Средства измерения»
 *  became «База данных → Средства измерений» (`ob_measuring`); `si` / `instrument` stay in the address. */
export const MOVED_TAB_NAMES: Readonly<Record<string, Readonly<Record<string, string>>>> = {
  quality: { instruments: "ob_measuring" },
};

/** Sections that are gone, and where their old links land: «Отгрузка» merged into «Приёмка с производства» (owner 29.10). */
export const SECTION_ALIASES: Readonly<Record<string, Section>> = { labeldesigner: "machines", issues: "kitting", handout: "kitting", shipping: "intake", equipment: "stock", shipdata: "intake" };

/** Параметры адреса, которые несёт старая ссылка: «Данные отправок» влились в доску — `?section=shipdata` открывает её
 *  с чипом «Только с пробелами» (владелец 27.11). */
export const ALIAS_PARAMS: Readonly<Record<string, Readonly<Record<string, string>>>> = { shipdata: { filter: "gaps" } };

/** An old section that became a sub-tab of its new one: `?section=equipment` opens «Склад» on «Оборудование» (owner 29.10). */
export const ALIAS_VIEW: Readonly<Record<string, string>> = { equipment: "equipment" };

/** The section a link to `section` + `tab` lands in now: the moved tab's new section, or `section` itself. */
export function sectionOfTab(section: string, tab: string | null | undefined): string {
  return (tab && MOVED_TABS[section]?.[tab]) || SECTION_ALIASES[section] || section;
}

export function hasAccess(
  permissions: Principal["permissions"],
  permission?: string,
  minimum: AccessMode = "view",
) {
  if (!permission) return true;
  const actual = permissions[permission];
  return actual === "edit" || (minimum === "view" && actual === "view");
}

/** Levels that edit every section and alone see «Доступы», «Сотрудники» and the administrator's tools (backend
 *  identity FULL_ACCESS_LEVELS). */
export const FULL_ACCESS_LEVELS: ReadonlySet<string> = new Set(["superadmin", "admin"]);

/** The effective access level key: `access_level`, or the one element of `roles` (it holds the level key too). */
export function accessLevelOf(principal: Principal): string {
  return principal.access_level ?? principal.roles[0] ?? "";
}

/** superadmin / admin: every section on edit and the administrator's tools, whatever the matrix says. */
export function hasFullAccess(principal: Principal): boolean {
  return FULL_ACCESS_LEVELS.has(accessLevelOf(principal));
}

/** The section is open at `minimum` (default: for reading): a full-access level, or the matrix says so. */
export function canSee(principal: Principal, section: string, minimum: AccessMode = "view"): boolean {
  return hasFullAccess(principal) || hasAccess(principal.permissions, section, minimum);
}

/** Legacy journal links are resolved only after authentication. Warehouse readers need no machine access. */
export function manualJobsDestination(principal: Principal): "machines" | "stock" | null {
  if (canSee(principal, "production") || canSee(principal, "myops")) return "machines";
  return canSee(principal, "warehouse") ? "stock" : null;
}

/** «Режим просмотра» (ID-6): edit controls only when the backend would pass the write too — the section is on edit
 *  (`minimum` can ask for less), or the level is a full-access one. */
export function canAct(principal: Principal, section: string, minimum: AccessMode = "edit"): boolean {
  return canSee(principal, section, minimum);
}

/** The write controls of a screen: `canAct`, but never while «Смотреть как сотрудник» is on (the server refuses every
 *  write of a viewing session with 403 — the buttons are off up front). `canAct` itself stays the person's rights: the
 *  menu, «Моя работа» and the home screen read who someone is from it, and that must not change in the view. */
export function canWrite(principal: Principal, section: string): boolean {
  return !principal.viewing && canAct(principal, section);
}

// The sections of one's own work: filing and own rows, own operations. Edit rights here do not make a person someone
// who runs the shop or the system.
const OWN_WORK_SECTIONS: readonly string[] = ["newrequest", "myrequests", "myops"];

/** Edits something beyond one's own work, or has full access: who is told that an update failed. A rank-and-file
 *  operator (own operations and own requests only) is not. */
export function runsTheSystem(principal: Principal): boolean {
  return hasFullAccess(principal) || Object.entries(principal.permissions)
    .some(([section, mode]) => mode === "edit" && !OWN_WORK_SECTIONS.includes(section));
}

export function hasNavAccess(principal: Principal, item: NavItem, capabilities: NavCapabilities = {}) {
  // A capability the server confirmed is needed on top of the item's own key (`eqsetup` for «Наладка»).
  if (item.capability && capabilities[item.capability] !== true) return false;
  if (item.fullAccessOnly) return hasFullAccess(principal);
  if (hasFullAccess(principal)) return true;
  if (item.alsoPermission?.some((key) => hasAccess(principal.permissions, key, item.minimum))) return true;
  return (
    hasAccess(principal.permissions, item.permission, item.minimum) &&
    (!item.anyPermission || item.anyPermission.some((key) => hasAccess(principal.permissions, key, item.minimum)))
  );
}

/** The card opens for reading only: every key that opens it is granted as «view» (never for a full-access level). */
export function isViewOnly(principal: Principal, item: NavItem): boolean {
  if (hasFullAccess(principal)) return false;
  const own = item.permission ? [item.permission] : item.anyPermission ?? [];
  const keys = item.alsoReadOnly ? own : [...own, ...(item.alsoPermission ?? [])];
  const modes = keys.map((key) => principal.permissions[key]).filter(Boolean);
  // Opened only through a read-only `alsoPermission` key — read only.
  if (item.alsoReadOnly && !modes.length) return Boolean(item.alsoPermission?.some((key) => principal.permissions[key]));
  return modes.length > 0 && !modes.includes("edit");
}

export function visibleNav(principal: Principal, capabilities: NavCapabilities = {}) {
  return NAV.filter((item) => hasNavAccess(principal, item, capabilities));
}

/** Blocks with at least one section this principal may open, sections in block order. */
export function visibleBlocks(principal: Principal, capabilities: NavCapabilities = {}) {
  const items = visibleNav(principal, capabilities);
  // A screen opened from another section is no menu item; one marked `menuWithoutParent` is, while that section is
  // closed to this person (a level with «Заявки» but no «Снабжение» keeps its way in).
  const inMenu = (item: NavItem) => !item.within || (item.menuWithoutParent && !items.some(({ id }) => id === item.within));
  // «Снабжение» is shown as its tabs, in the order of doing; «Сегодня» is the buyer's own list, closed to a reader.
  const expand = (item: NavItem): NavItem[] => item.id !== "procurement" ? [item]
    : PROCUREMENT_TABS
      .filter(([tab]) => !(tab === "today" && isViewOnly(principal, item)))
      .map(([tab, label, sub]) => ({ ...item, tab, label, sub }));
  return BLOCKS
    .map((block) => {
      const menu = items.filter((item) => item.block === block.id && inMenu(item)).flatMap(expand);
      const documents = menu.findIndex((item) => item.id === "primarydocs");
      const orders = menu.findIndex((item) => item.id === "procurement" && item.tab === "orders");
      if (documents >= 0 && orders >= 0) menu.splice(orders + 1, 0, ...menu.splice(documents, 1));
      return { ...block, items: menu };
    })
    .filter((block) => block.items.length > 0);
}

/* «Моя работа» (RD5a, UX-проход 09.12.2026): 3–5 экранов, с которых человек начинает день, — «Быстрый переход» главной и
   первый блок меню. Кто он, решают только его права (правка раздела), ни одно право не меняется: наборы идут по порядку,
   подходящий набор берётся целиком (пункты — по своему ключу правки), пока не наберётся три пункта. Правка «ОТК» стоит
   первой: на уровне «Бригадир» её даёт только личное исключение контролёра, остальное у него — права бригадира. */
type WorkPick = { id: Section; tab?: string; label?: string; sub?: string; edit?: string[] };
const WORK_SETS: ReadonlyArray<{ when: (principal: Principal) => boolean; items: WorkPick[] }> = [
  { when: hasFullAccess, items: [{ id: "staff" }, { id: "access" }, { id: "operations" }] },
  { when: (p) => canAct(p, "quality"), items: [
    { id: "quality" }, { id: "registry" },
    { id: "references", tab: "ob_measuring", label: "Средства измерений", sub: "поверка · сроки · паспорта" },
  ] },
  { when: (p) => canAct(p, "techcards"), items: [{ id: "techcards" }, { id: "projects" }, { id: "references", edit: ["erpref", "erptctpl"] }] },
  { when: (p) => canAct(p, "projects") || canAct(p, "shipping"), items: [{ id: "projects" }, { id: "prodplan" }, { id: "intake", edit: ["shipping"] }] },
  { when: (p) => canAct(p, "procurement"), items: [{ id: "procurement", tab: "today" }, { id: "procurement", tab: "requests" }, { id: "procurement", tab: "orders" }] },
  { when: (p) => ["receiving", "warehouse", "fulfillment", "handout", "shipping_goods"].some((key) => canAct(p, key)), items: [
    { id: "receiving", edit: ["receiving"] }, { id: "stock", edit: ["warehouse"] }, { id: "kitting", edit: ["fulfillment", "handout"] },
    { id: "intake", edit: ["shipping_goods"] },
  ] },
  { when: (p) => canAct(p, "production"), items: [{ id: "production" }, { id: "prodplan" }, { id: "quality" }] },
  { when: (p) => canAct(p, "myops"), items: [{ id: "myops" }, { id: "machines" }] },
];
const MY_WORK_MIN = 3;
const MY_WORK_MAX = 5;

/* Отдел сотрудника (карточка «Сотрудники»; список отделов правит администратор, потому совпадение по смыслу слова, а не
   по точной строке): кладовщик и контролёр ОТК сидят на уровне «Бригадир», снабженец — на «Техническом руководителе»,
   их работу уровень не выдаёт. Права не меняются: из набора отдела берутся только экраны, открытые человеку. Порядок
   проверки важен: «Отдел технического контроля» раньше «Технического отдела». */
const DEPARTMENT_SETS: ReadonlyArray<{ name: string; match: RegExp; items: WorkPick[] }> = [
  { name: "ОТК", match: /(^|[^а-я])отк([^а-я]|$)|технич[а-я]*\s+контрол|качеств/i, items: [
    { id: "quality" }, { id: "registry" },
    { id: "references", tab: "ob_measuring", label: "Средства измерений", sub: "поверка · сроки · паспорта" },
  ] },
  { name: "Склад", match: /склад|кладов/i, items: [{ id: "receiving" }, { id: "stock" }, { id: "kitting" }, { id: "intake" }] },
  { name: "Снабжение", match: /снабж|закуп/i, items: [
    { id: "procurement", tab: "today" }, { id: "procurement", tab: "requests" }, { id: "procurement", tab: "orders" }, { id: "primarydocs" },
  ] },
  { name: "Технический отдел", match: /технич|технолог/i, items: [{ id: "techcards" }, { id: "projects" }, { id: "references" }] },
  { name: "Монтаж", match: /монтаж/i, items: [{ id: "myops" }, { id: "machines" }] },
  { name: "Производство", match: /производств|цех/i, items: [{ id: "production" }, { id: "myops" }, { id: "machines" }] },
];

/** The department's work set, or null for «Руководящий состав», full access and any department not in the table. */
function departmentSet(principal: Principal) {
  if (hasFullAccess(principal)) return null;
  const name = principal.user.department ?? "";
  return DEPARTMENT_SETS.find((set) => set.match.test(name)) ?? null;
}

function workEntry(item: NavItem, pick: WorkPick): NavItem {
  const tab = pick.tab ? PROCUREMENT_TABS.find(([key]) => key === pick.tab) : undefined;
  return { ...item, ...(pick.tab ? { tab: pick.tab } : {}),
    ...(tab ? { label: tab[1], sub: tab[2] } : {}), ...(pick.label ? { label: pick.label } : {}), ...(pick.sub ? { sub: pick.sub } : {}) };
}

/** True when «Моя работа» of this person follows their department (then the home page splits «Мои дела» into own and «Могу помочь»). */
export function worksByDepartment(principal: Principal, capabilities: NavCapabilities = {}): boolean {
  return departmentSet(principal) !== null && myWorkParts(principal, capabilities).byDepartment > 0;
}

function myWorkParts(principal: Principal, capabilities: NavCapabilities) {
  const open = visibleNav(principal, capabilities);
  const picked: NavItem[] = [];
  const add = (pick: WorkPick) => {
    const item = open.find(({ id }) => id === pick.id);
    if (!item) return;
    // A reader of «Снабжение» has no «Сегодня» (the buyer's own list).
    if (pick.id === "procurement" && pick.tab === "today" && isViewOnly(principal, item)) return;
    const entry = workEntry(item, pick);
    if (!picked.some((other) => navKey(other) === navKey(entry))) picked.push(entry);
  };
  const own = departmentSet(principal);
  if (own) own.items.forEach(add);
  const byDepartment = picked.length;
  // Too few from the department (or an unknown one): the rights-based sets complete it, as before.
  for (const set of WORK_SETS) {
    if (picked.length >= MY_WORK_MIN) break;
    if (!set.when(principal)) continue;
    for (const pick of set.items) {
      if (pick.edit && !pick.edit.some((key) => canAct(principal, key))) continue;
      add(pick);
    }
  }
  return { items: picked.slice(0, MY_WORK_MAX), byDepartment: Math.min(byDepartment, MY_WORK_MAX) };
}

/** The person's own screens, in the order they are used; each is a menu item open to them. */
export function myWork(principal: Principal, capabilities: NavCapabilities = {}): NavItem[] {
  return myWorkParts(principal, capabilities).items;
}

/** The sidebar blocks a person opened (RD5a), kept per viewer as the list of OPEN blocks. `open: null` — never chosen:
 *  the default applies (folded for a person with «Моя работа», open without). The list means the same whatever the
 *  default, so gaining or losing «Моя работа» flips no block the person chose. */
export function useOpenBlocks(storageKey: string | null) {
  const saved = useMemo<ReadonlySet<string> | null>(() => {
    try {
      const value: unknown = storageKey ? JSON.parse(window.localStorage.getItem(storageKey) ?? "null") : null;
      return Array.isArray(value) ? new Set(value.filter((item): item is string => typeof item === "string")) : null;
    } catch {
      return null;
    }
  }, [storageKey]);
  const [state, setState] = useState<{ key: string | null; open: ReadonlySet<string> | null }>({ key: storageKey, open: saved });
  const open = state.key === storageKey ? state.open : saved;
  /** Open or fold `id`; the first choice starts from `defaults` (the blocks open by default). */
  function toggle(id: string, defaults: readonly string[]) {
    const next = new Set(open ?? defaults);
    if (!next.delete(id)) next.add(id);
    setState({ key: storageKey, open: next });
    try {
      if (storageKey) window.localStorage.setItem(storageKey, JSON.stringify([...next]));
    } catch {
      // Keep the control usable when browser storage is unavailable.
    }
  }
  return { open, toggle };
}

/** A query parameter of the address bar ("" when absent): the pages read their starting filter from it (`?q=`). */
export function urlParam(name: string): string {
  return new URLSearchParams(window.location.search).get(name) ?? "";
}

export function isSection(value: string | null): value is Section {
  return value === "manualjobs" || NAV.some(({ id }) => id === value);
}

export function isBlock(value: string | null): value is BlockId {
  return BLOCKS.some(({ id }) => id === value);
}

/** Open a section with exactly these parameters (the global search): `?section=…&tab=…&q=…`, no leftovers. */
export function openPlace(section: string, params: Record<string, string> = {}) {
  // Unsaved edits on the open screen: the shell asks first (the same window as a menu click) and runs this on «Уйти».
  if (hasUnsaved()) {
    const request: NavigateRequest = { proceed: () => openPlaceNow(section, params), handled: false };
    window.dispatchEvent(new CustomEvent(NAVIGATE_REQUEST, { detail: request }));
    if (!request.handled) request.proceed();
    return;
  }
  openPlaceNow(section, params);
}

/** `erp:navigate-request`: a move with unsaved edits waits for the shell's «Уйти без сохранения?» (`detail.proceed`). */
export const NAVIGATE_REQUEST = "erp:navigate-request";
export interface NavigateRequest { proceed: () => void; handled: boolean }

function openPlaceNow(section: string, params: Record<string, string>) {
  const url = new URL(window.location.href);
  url.search = "";
  url.searchParams.set("section", sectionOfTab(section, params.tab));
  for (const [key, value] of Object.entries(params)) url.searchParams.set(key, value);
  window.history.pushState({}, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** A UPD's card in «Снабжение → Первичная документация» (`&upd=<id>`), from any screen that names the document. */
export function openUpdCard(id: string) {
  openPlace("primarydocs", { tab: "upd", upd: id });
}

/** Go to another section the way the menu does: only `?section=…` and `extra` in the address bar (the previous screen's
 *  parameters stay behind), plus a popstate for the shell. */
export function openSection(section: string, extra: Record<string, string> = {}) {
  openPlace(section, extra);
}

/** Write one parameter of the current screen into the address bar without a history step (a tab, a filter chip):
 *  F5 and a copied link open the same view. `null` or `fallback` removes it — the default view keeps a short address. */
export function setUrlParam(name: string, value: string | null, fallback?: string) {
  const url = new URL(window.location.href);
  if (value === null || value === "" || value === fallback) url.searchParams.delete(name);
  else url.searchParams.set(name, value);
  if (url.search === window.location.search) return;
  window.history.replaceState(window.history.state, "", url);
}

/** A tab or a one-of filter kept in the address bar (`?tab=…`, `?view=…`): read on open and on Back/Forward, written on
 *  change. An unknown value in the address opens `fallback`. */
export function useUrlChoice<T extends string>(name: string, allowed: readonly T[], fallback: T): [T, (next: T) => void] {
  const read = () => {
    const value = urlParam(name);
    return (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
  };
  const [value, setValue] = useState<T>(read);
  const latest = useRef({ read, fallback });
  latest.current = { read, fallback };
  useEffect(() => {
    const listener = () => setValue(latest.current.read());
    window.addEventListener("popstate", listener);
    return () => window.removeEventListener("popstate", listener);
  }, []);
  const choose = useCallback((next: T) => {
    setValue(next);
    setUrlParam(name, next, latest.current.fallback);
  }, [name]);
  return [value, choose];
}
