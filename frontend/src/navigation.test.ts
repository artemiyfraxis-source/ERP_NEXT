import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { ACCESS_LEVEL_LABELS, accessLevelLabel, type AccessMode, type Principal } from "./api";
import {
  ALIAS_PARAMS, BLOCKS, SECTION_ALIASES, MOVED_TABS, MOVED_TAB_NAMES, NAV, canAct, canSee, canWrite, hasFullAccess, isSection, isViewOnly, manualJobsDestination, myWork, navKey, worksByDepartment, procurementMenuTab, runsTheSystem, sectionOfTab,
  openSection, openUpdCard, setUrlParam, useUrlChoice, visibleBlocks, visibleNav,
} from "./navigation";

const user = { id: "1", email: "u@example.test", name: "Сотрудник", department: "КБ" };

const journalGrants = [undefined, "view", "edit"] as const;
it.each(journalGrants.flatMap(production => journalGrants.flatMap(myops => journalGrants.map(warehouse => ({ production, myops, warehouse })))))
  ("resolves legacy journal grants %j and never restores its menu item", grants => {
    const permissions = Object.fromEntries(Object.entries(grants).filter(([, mode]) => mode)) as Principal["permissions"];
    const person = as("operator", permissions);
    expect(manualJobsDestination(person)).toBe(grants.production || grants.myops ? "machines" : grants.warehouse ? "stock" : null);
    expect(visibleNav(person).some(item => item.id === "manualjobs")).toBe(false);
    expect(isSection("manualjobs")).toBe(true);
  });

it.each(["admin", "superadmin"])("opens the legacy equipment journal for full access %s", level => {
  expect(manualJobsDestination(as(level, {}))).toBe("machines");
});

it("does not send a quality-only reader to the work journal", () => {
  expect(manualJobsDestination(as("operator", { quality: "edit" }))).toBeNull();
});

it("shows equipment setup only with «Наладка оборудования» (eqsetup) and after server discovery", () => {
  for (const person of [as("admin", {}), as("operator", { eqsetup: "view" }), as("buyer", { production: "edit", eqsetup: "edit" })]) {
    expect(visibleNav(person).some(item => item.id === "equipmentsetup")).toBe(false);
    expect(visibleNav(person, { equipmentSetup: true }).some(item => item.id === "equipmentsetup")).toBe(true);
  }
  // Without the section the item stays hidden even when the server would answer (owner 20.11.2026: its own section).
  for (const person of [as("operator", {}), as("foreman", { production: "edit", myops: "edit" })]) {
    expect(visibleNav(person, { equipmentSetup: true }).some(item => item.id === "equipmentsetup")).toBe(false);
  }
});

it("keeps «Наладка оборудования» inside «Оборудование»: a menu item only for whom «Оборудование» is closed", () => {
  const inMenu = (person: Principal) => visibleBlocks(person, { equipmentSetup: true }).find(block => block.id === "prod")?.items
    .some(item => item.id === "equipmentsetup") ?? false;
  expect(inMenu(as("admin", {}))).toBe(false);
  expect(inMenu(as("buyer", { production: "edit", eqsetup: "edit" }))).toBe(false);
  expect(inMenu(as("operator", { eqsetup: "edit" }))).toBe(true);
  expect(inMenu(as("operator", {}))).toBe(false);
  expect(NAV.find(item => item.id === "machines")?.label).toBe("Оборудование");
});

// Access levels (owner 04.10.2026): `roles` holds the level key, `access_level` repeats it; screens read sections only.
function as(level: string, permissions: Record<string, AccessMode>): Principal {
  return { user, roles: [level], access_level: level, permissions };
}

function layout(principal: Principal) {
  return Object.fromEntries(visibleBlocks(principal).map((block) => [block.title, block.items.map((item) => item.label)]));
}

const section = (principal: Principal, block: string) => layout(principal)[block] ?? [];

const ALL_EDIT = Object.fromEntries(
  ["staffdir", "projects", "techcards", "erptctpl", "tcgen", "newrequest", "myrequests", "requests", "procurement",
    "receiving", "warehouse", "fulfillment", "handout", "production", "myops", "quality", "shipping", "shipping_goods",
    "erpref", "operations"].map((key) => [key, "edit" as AccessMode]),
);

const BUYER_MENU = ["Сегодня", "Заявки", "Запросы КП", "Закупка", "Счета и поставки", "Первичная документация", "Статистика"];
const READER_MENU = BUYER_MENU.filter((label) => label !== "Сегодня");

it("places primary documents after orders in supply, hides the empty docs block and preserves UPD deep links", () => {
  const blocks = visibleBlocks(as("operator", { procurement: "view" }));
  const supply = blocks.find(block => block.id === "supply")!;
  const orders = supply.items.findIndex(item => item.tab === "orders");
  expect(supply.items[orders + 1]).toMatchObject({ id: "primarydocs", block: "supply", permission: "procurement" });
  expect(blocks.some(block => block.id === "docs")).toBe(false);
  const previous = window.location.href;
  try {
    openUpdCard("upd-42");
    const params = new URLSearchParams(window.location.search);
    expect(Object.fromEntries(params)).toEqual({ section: "primarydocs", tab: "upd", upd: "upd-42" });
  } finally {
    window.history.replaceState({}, "", previous);
  }
});

const EVERYTHING = {
  "Производство": ["Проекты", "Ресурсное планирование", "Оборудование", "Задания", "ОТК", "Реестр изделий"],
  // «Мои заявки» and «Заявки» are no menu items (Витя's edits 2–3): the card and «Снабжение → Заявки» open them.
  "Снабжение": ["Оформить заявку", ...BUYER_MENU],
  "Склад": ["Приёмка", "Склад", "Комплектация и выдача", "Приёмка с производства"],
  "Менеджмент": ["Производственный план"],
  "Справочники": ["База данных", "Закупка", "Заказчики"],
  "Администрирование": ["Сотрудники", "Доступы", "Системный журнал"],
};

it("keeps work blocks in their order and administrative tools in their own block", () => {
  expect(BLOCKS.map((block) => block.title)).toEqual(["Производство", "Склад", "Снабжение", "Менеджмент", "Документация", "Справочники", "Администрирование"]);
});

it("shows superadmin and admin every block, «Доступы» and «Сотрудники» included, whatever the permissions map holds", () => {
  for (const level of ["superadmin", "admin"]) {
    expect(layout(as(level, ALL_EDIT))).toEqual(EVERYTHING);
    // The backend map is not what makes a full level: an empty or partial one changes nothing.
    expect(layout(as(level, {}))).toEqual(EVERYTHING);
    expect(layout(as(level, { production: "view" }))).toEqual(EVERYTHING);
  }
});

// The default matrix of the plan (backend identity LEVEL_SEED) for every other level.
const OWN = { newrequest: "edit", myrequests: "edit" } as const;
const OPERATOR = { ...OWN, myops: "edit", receiving: "view", warehouse: "view", erpref: "view" } as const;
const FOREMAN = {
  ...OWN, production: "edit", myops: "edit", receiving: "edit", warehouse: "edit", fulfillment: "edit", handout: "edit",
  shipping_goods: "edit", procurement: "view", quality: "view",
} as const;
const TECH_LEAD = {
  ...OWN, projects: "edit", techcards: "edit", erptctpl: "edit", tcgen: "edit", erpref: "edit", production: "edit",
  procurement: "edit", requests: "edit", fulfillment: "edit", receiving: "view", warehouse: "view", handout: "view",
  quality: "view", shipping: "view",
} as const;
const COMMERCIAL = {
  ...OWN, projects: "view", shipping: "view", procurement: "view", warehouse: "view", production: "view", requests: "edit",
} as const;

it("gives the operator the request form, own rows, own tasks and read-only stock", () => {
  expect(layout(as("operator", OPERATOR))).toEqual({
    "Производство": ["Оборудование", "Задания"],
    "Снабжение": ["Оформить заявку"],
    "Склад": ["Приёмка", "Склад"],
    "Справочники": ["База данных"],
  });
});

it("gives the foreman the shop, the stock and the storekeeper's shipping, of the reference books only purchasing's", () => {
  expect(layout(as("foreman", FOREMAN))).toEqual({
    "Производство": ["Ресурсное планирование", "Оборудование", "Задания", "ОТК", "Реестр изделий"],
    "Снабжение": ["Оформить заявку", ...READER_MENU],
    "Склад": ["Приёмка", "Склад", "Комплектация и выдача", "Приёмка с производства"],
    "Менеджмент": ["Производственный план"],
    // ОТК (`quality`) входит в «Базу данных» ради одной вкладки — «Средства измерений» (ОТК-1).
    "Справочники": ["База данных", "Закупка", "Заказчики"],
  });
});

it("gives the technical lead projects, planning, the whole supply block and the reference book", () => {
  expect(layout(as("tech_lead", TECH_LEAD))).toEqual({
    "Производство": ["Проекты", "Ресурсное планирование", "Оборудование", "ОТК", "Реестр изделий"],
    "Снабжение": ["Оформить заявку", ...BUYER_MENU],
    "Склад": ["Приёмка", "Склад", "Комплектация и выдача", "Приёмка с производства"],
    "Менеджмент": ["Производственный план"],
    "Справочники": ["База данных", "Закупка", "Заказчики"],
  });
});

it("gives the commercial lead projects, the supply sheets and shipping for reading", () => {
  expect(layout(as("commercial", COMMERCIAL))).toEqual({
    "Производство": ["Проекты", "Ресурсное планирование", "Оборудование", "Реестр изделий"],
    "Снабжение": ["Оформить заявку", ...READER_MENU],
    "Склад": ["Склад", "Приёмка с производства"],
    "Менеджмент": ["Производственный план"],
    "Справочники": ["Закупка", "Заказчики"],
  });
});

// «Задания» is the section `myops`, split off `production` (owner 04.10.2026).
it("opens «Задания» by myops alone, for any level", () => {
  const tasks = (principal: Principal) => section(principal, "Производство").includes("Задания");
  expect(tasks(as("operator", { ...OWN }))).toBe(false);
  expect(tasks(as("operator", { ...OWN, myops: "view" }))).toBe(true);
  expect(tasks(as("operator", { ...OWN, myops: "edit" }))).toBe(true);
  // The planning key does not open the executor's screen.
  expect(tasks(as("operator", { production: "edit" }))).toBe(false);
  expect(tasks(as("foreman", { production: "edit" }))).toBe(false);
  expect(tasks(as("foreman", { myops: "view" }))).toBe(true);
  expect(tasks(as("admin", {}))).toBe(true);
});

it("opens «Ресурсное планирование» and «Производственный план» by production, not by myops", () => {
  expect(section(as("operator", { myops: "edit" }), "Производство")).toEqual(["Оборудование", "Задания"]);
  expect(section(as("operator", { myops: "edit" }), "Менеджмент")).toEqual([]);
  expect(section(as("foreman", { production: "view" }), "Производство")).toEqual(["Ресурсное планирование", "Оборудование", "Реестр изделий"]);
  expect(section(as("foreman", { production: "view" }), "Менеджмент")).toEqual(["Производственный план"]);
});

// «ОТК» is the section `quality` (owner 04.10.2026): any grant opens the card, the page shows what the grant allows.
it("opens «ОТК» by the quality key, not by production", () => {
  const quality = (principal: Principal) => section(principal, "Производство").includes("ОТК");
  expect(quality(as("foreman", { quality: "view" }))).toBe(true);
  expect(quality(as("foreman", { quality: "edit" }))).toBe(true);
  expect(quality(as("foreman", { production: "edit" }))).toBe(false);
  expect(quality(as("tech_lead", { production: "edit", myops: "edit" }))).toBe(false);
  expect(quality(as("operator", {}))).toBe(false);
  expect(quality(as("superadmin", {}))).toBe(true);
});

it("keeps «Ресурсное планирование» in the production block next to «ОТК»", () => {
  expect(section(as("foreman", { production: "edit", quality: "edit" }), "Производство")).toEqual(["Ресурсное планирование", "Оборудование", "ОТК", "Реестр изделий"]);
});

// «Реестр изделий» (владелец 02.12.2026): свой пункт «Производства», читают просмотр «Производства» или «ОТК».
it("opens «Реестр изделий» by production or quality, not by the stock", () => {
  const registry = (principal: Principal) => section(principal, "Производство").includes("Реестр изделий");
  expect(registry(as("foreman", { quality: "view" }))).toBe(true);
  expect(registry(as("foreman", { production: "view" }))).toBe(true);
  expect(registry(as("operator", { myops: "edit", warehouse: "edit" }))).toBe(false);
});

it("opens «Приёмка с производства» by either shipping key; «Отгрузка» is no menu item since 29.10", () => {
  const intake = (principal: Principal) => section(principal, "Склад").includes("Приёмка с производства");
  expect(intake(as("commercial", { shipping: "view" }))).toBe(true);
  expect(intake(as("foreman", { shipping_goods: "view" }))).toBe(true);
  expect(intake(as("foreman", { shipping_goods: "edit" }))).toBe(true);
  expect(intake(as("foreman", { production: "edit", receiving: "edit" }))).toBe(false);
  expect(section(as("admin", {}), "Склад")).not.toContain("Отгрузка");
  expect(sectionOfTab("shipping", null)).toBe("intake");
  expect(sectionOfTab("shipping", "journal")).toBe("intake");
});

it("hides «Оформить заявку» from a view-only grant on newrequest", () => {
  // Without «Снабжение» the «Заявки» register stays in the menu: it is the person's only way in.
  expect(section(as("operator", { newrequest: "view", myrequests: "edit", requests: "view" }), "Снабжение"))
    .toEqual(["Заявки"]);
});

it("NAV-SECTIONS: closing «Заявки» keeps the form and own rows", () => {
  expect(section(as("operator", OWN), "Снабжение")).toEqual(["Оформить заявку"]);
  expect(visibleNav(as("operator", OWN)).map(({ id }) => id)).toContain("myrequests"); // open from the personal card
  // «Заявки» no longer opens the other two.
  expect(section(as("operator", { requests: "edit" }), "Снабжение")).toEqual(["Заявки"]);
});

it("Витя's edits 2–3: «Мои заявки» and «Заявки» leave the menu, both still open by their keys", () => {
  const buyer = as("tech_lead", { ...OWN, requests: "edit", procurement: "edit" });
  expect(section(buyer, "Снабжение")).toEqual(["Оформить заявку", ...BUYER_MENU]);
  expect(visibleNav(buyer).map(({ id }) => id)).toEqual(expect.arrayContaining(["myrequests", "requests"]));
  const register = NAV.find(({ id }) => id === "requests")!;
  expect(register.within).toBe("procurement"); // the menu highlights «Заявки» of «Снабжение» on the register
});

it("«Справочники → Заказчики» opens by either shipping key and stays hidden without them", () => {
  const books = (principal: ReturnType<typeof as>) => visibleBlocks(principal).find((block) => block.id === "refs")?.items.map((item) => item.id) ?? [];
  expect(books(as("commercial", { shipping: "view" }))).toEqual(["customers"]);
  expect(books(as("foreman", { shipping_goods: "edit" }))).toEqual(["customers"]);
  expect(books(as("technologist", { erpref: "edit", procurement: "view", warehouse: "edit" }))).toEqual(["references", "purchasingrefs"]);
  expect(books(as("admin", {}))).toEqual(["references", "purchasingrefs", "customers"]);
});

it("sends an old link of a moved «Лист закупки» tab to its new section through one table", () => {
  for (const tab of ["directory", "items", "catalog", "settings"]) expect(sectionOfTab("procurement", tab)).toBe("purchasingrefs");
  for (const tab of ["upd", "invoices", "chain", "docsearch"]) expect(sectionOfTab("procurement", tab)).toBe("primarydocs");
  for (const tab of ["today", "requests", "rfq", "orders", "queues", "sheet", "suppliers", "kpi", null, undefined]) {
    expect(sectionOfTab("procurement", tab)).toBe("procurement");
  }
  expect(sectionOfTab("stock", "upd")).toBe("stock"); // only «Снабжение»'s tabs moved
  expect(Object.values(MOVED_TABS.procurement).every((target) => NAV.some(({ id }) => id === target))).toBe(true);
});

it("sends the old «ОТК → ВАЦ — рабочее место» link to the analyser card in «Оборудовании», the other ОТК tabs stay", () => {
  expect(sectionOfTab("quality", "vna")).toBe("machines");
  for (const tab of ["queue", "vswr", "rejects", null]) expect(sectionOfTab("quality", tab)).toBe("quality");
  // «ОТК → Средства измерения» ушла в «Базу данных · Средства измерений» (ОТК-1): тот же адрес, другая вкладка.
  expect(sectionOfTab("quality", "instruments")).toBe("references");
  expect(MOVED_TAB_NAMES.quality.instruments).toBe("ob_measuring");
  // Whoever opened the workplace in ОТК opens «Оборудование» too; it stays theirs to read only.
  // ОТК on edit reads it only: its mode never lifts «только просмотр» (review of #999).
  const machines = NAV.find(({ id }) => id === "machines")!;
  const controller = as("operator", { quality: "edit" });
  expect(visibleNav(controller).some(({ id }) => id === "machines")).toBe(true);
  expect(isViewOnly(controller, machines)).toBe(true);
  expect(isViewOnly(as("operator", { quality: "edit", production: "view" }), machines)).toBe(true);
  expect(isViewOnly(as("operator", { quality: "edit", myops: "edit" }), machines)).toBe(false);
  expect(visibleNav(as("operator", { quality: "view" })).some(({ id }) => id === "machines")).toBe(true);
  expect(manualJobsDestination(as("operator", { warehouse: "edit" }))).toBe("stock");
});

it("one «Комплектация и выдача» section opens by either key; the old links land in it", () => {
  expect(section(as("foreman", { fulfillment: "edit" }), "Склад")).toEqual(["Комплектация и выдача"]);
  expect(section(as("foreman", { handout: "edit" }), "Склад")).toEqual(["Комплектация и выдача"]);
  expect(section(as("foreman", { handout: "view" }), "Склад")).toEqual(["Комплектация и выдача"]);
  expect(SECTION_ALIASES.issues).toBe("kitting");
  expect(SECTION_ALIASES.handout).toBe("kitting");
  expect(sectionOfTab("issues", null)).toBe("kitting");
});

it("hides a block with no section the principal may open", () => {
  const blocks = visibleBlocks(as("operator", {}));
  expect(blocks).toEqual([]);
});

it("opens a section by its key and the mode alone: no level name decides, a missing key closes it", () => {
  // A grant is the whole decision — the level's name adds nothing and takes nothing away.
  for (const level of ["operator", "foreman", "tech_lead", "commercial"]) {
    expect(section(as(level, { procurement: "edit" }), "Снабжение")).toEqual(BUYER_MENU);
    expect(section(as(level, { procurement: "view" }), "Снабжение")).toEqual(READER_MENU);
    expect(section(as(level, { procurement: "view" }), "Документация")).toEqual([]);
    expect(section(as(level, { procurement: "view" }), "Справочники")).toEqual(["Закупка"]);
    expect(section(as(level, { receiving: "view" }), "Склад")).toEqual(["Приёмка"]);
    expect(section(as(level, { warehouse: "view" }), "Склад")).toEqual(["Склад"]);
  }
  expect(layout(as("tech_lead", {}))).toEqual({});
});

it("opens techcards, templates and the reference book by their own keys to any level (ID-3)", () => {
  // The ЭТК screen opens from the project card, as in SUPPLYMAP — no card or menu item of its own.
  expect(section(as("operator", { techcards: "view" }), "Производство")).toEqual([]);
  // «База данных» holds templates and the reference book as tabs: either key opens it (owner, 29.09.2026).
  expect(section(as("foreman", { erptctpl: "view" }), "Справочники")).toEqual(["База данных"]);
  expect(section(as("commercial", { erpref: "view" }), "Справочники")).toEqual(["База данных"]);
  // The generator has no card of its own (SUPPLYMAP: a right, not a screen).
  expect(section(as("operator", { tcgen: "view" }), "Производство")).toEqual([]);
});

it("opens «Доступы» and «Сотрудники» to superadmin and admin alone, not by any matrix grant", () => {
  for (const level of ["superadmin", "admin"]) {
    expect(section(as(level, {}), "Администрирование")).toEqual(
      ["Сотрудники", "Доступы", "Системный журнал"],
    );
  }
  for (const level of ["commercial", "tech_lead", "foreman", "operator"]) {
    const principal = as(level, { ...ALL_EDIT });
    expect(section(principal, "Администрирование")).not.toContain("Доступы");
    expect(section(principal, "Администрирование")).not.toContain("Сотрудники");
  }
});

it("opens «Системный журнал» by the operations key", () => {
  expect(section(as("tech_lead", { operations: "view" }), "Администрирование")).toEqual(["Системный журнал"]);
  expect(section(as("tech_lead", {}), "Администрирование")).toEqual([]);
});

it("keeps home and notification bookmarks available without making the inbox a menu item", () => {
  const principal = as("operator", {});
  expect(visibleNav(principal).find(({ id }) => id === "cabinet")?.label).toBe("Главная");
  expect(visibleNav(principal).some(({ id }) => id === "notifications")).toBe(true);
  expect(visibleBlocks(principal).flatMap(({ items }) => items).some(({ id }) => id === "notifications")).toBe(false);
});

it("tells a card open for reading only: all its keys are view grants, never for a full-access level", () => {
  const item = (id: string) => NAV.find((entry) => entry.id === id)!;
  const viewOnly = (principal: Principal, id: string) => isViewOnly(principal, item(id));
  expect(viewOnly(as("commercial", { warehouse: "view" }), "stock")).toBe(true);
  expect(viewOnly(as("commercial", { warehouse: "edit" }), "stock")).toBe(false);
  expect(viewOnly(as("commercial", {}), "stock")).toBe(false);
  // «Приёмка с производства» opens by either shipping key: reading only when neither is on edit.
  expect(viewOnly(as("foreman", { shipping_goods: "view" }), "intake")).toBe(true);
  expect(viewOnly(as("foreman", { shipping: "view", shipping_goods: "edit" }), "intake")).toBe(false);
  expect(viewOnly(as("commercial", { shipping: "edit" }), "intake")).toBe(false);
  // A card without a key of its own has nothing to be view-only about.
  expect(viewOnly(as("operator", {}), "notifications")).toBe(false);
  expect(viewOnly(as("admin", { warehouse: "view" }), "stock")).toBe(false);
});

it("names the seven access levels in Russian (and the admin-mode session) and shows an unknown key as it is", () => {
  expect(Object.keys(ACCESS_LEVEL_LABELS)).toEqual([
    "superadmin", "commercial", "tech_lead", "pm", "storekeeper", "foreman", "operator", "admin",
  ]);
  expect(accessLevelLabel("superadmin")).toBe("Суперадминистратор");
  expect(accessLevelLabel("pm")).toBe("Менеджер по проектам");
  expect(accessLevelLabel("storekeeper")).toBe("Кладовщик");
  expect(accessLevelLabel("admin")).toBe("Администратор");
  expect(accessLevelLabel("commercial")).toBe("Коммерческое руководство");
  expect(accessLevelLabel("tech_lead")).toBe("Технический руководитель");
  expect(accessLevelLabel("foreman")).toBe("Бригадир");
  expect(accessLevelLabel("operator")).toBe("Оператор");
  expect(accessLevelLabel("guest")).toBe("guest");
  expect(accessLevelLabel(undefined)).toBe("—");
});

it("tells a full-access level by the access level key, or by `roles` when the payload has none", () => {
  expect(hasFullAccess(as("superadmin", {}))).toBe(true);
  expect(hasFullAccess(as("admin", {}))).toBe(true);
  for (const level of ["commercial", "tech_lead", "foreman", "operator"]) expect(hasFullAccess(as(level, ALL_EDIT))).toBe(false);
  expect(hasFullAccess({ user, roles: ["admin"], permissions: {} })).toBe(true);
  expect(hasFullAccess({ user, roles: ["foreman"], permissions: ALL_EDIT })).toBe(false);
  expect(hasFullAccess({ user, roles: [], permissions: {} })).toBe(false);
});

it("lets a full-access level act in every section and nobody else beyond the matrix", () => {
  const admin = as("admin", {});
  expect(canAct(admin, "production")).toBe(true);
  expect(canAct(admin, "shipping_goods")).toBe(true);
  expect(canAct(admin, "quality")).toBe(true);
  expect(canSee(as("superadmin", {}), "warehouse")).toBe(true);
  // An edit grant acts, a view grant reads only, no key is closed — whatever the level is called.
  const foreman = as("foreman", { fulfillment: "edit", handout: "view" });
  expect(canAct(foreman, "fulfillment")).toBe(true);
  expect(canAct(foreman, "handout")).toBe(false);
  expect(canAct(foreman, "handout", "view")).toBe(true);
  expect(canAct(foreman, "procurement")).toBe(false);
  expect(canAct(foreman, "procurement", "view")).toBe(false);
  expect(canSee(foreman, "handout")).toBe(true);
  expect(canSee(foreman, "handout", "edit")).toBe(false);
  expect(canSee(foreman, "quality")).toBe(false);
  // A level's name never replaces the grant: the old full-access roles are plain levels now.
  expect(canAct(as("tech_lead", { fulfillment: "view" }), "fulfillment")).toBe(false);
  expect(canAct(as("operator", { fulfillment: "edit" }), "fulfillment")).toBe(true);
});

// Who is told that an update failed: not the rank-and-file operator whose edit rights are their own tasks and requests.
it("tells a person who runs the shop or the system from an operator with only their own work", () => {
  expect(runsTheSystem(as("operator", OPERATOR))).toBe(false);
  expect(runsTheSystem(as("operator", { ...OWN, myops: "edit" }))).toBe(false);
  expect(runsTheSystem(as("operator", {}))).toBe(false);
  expect(runsTheSystem(as("foreman", FOREMAN))).toBe(true);
  expect(runsTheSystem(as("operator", { ...OPERATOR, warehouse: "edit" }))).toBe(true);
  expect(runsTheSystem(as("commercial", COMMERCIAL))).toBe(true);
  // Reading is not running anything.
  expect(runsTheSystem(as("commercial", { production: "view", projects: "view" }))).toBe(false);
  expect(runsTheSystem(as("admin", {}))).toBe(true);
  expect(runsTheSystem(as("superadmin", {}))).toBe(true);
});

it("«Данные отправок» left the menu: the old link opens the intake board with the gaps filter, for manager and storekeeper alike", () => {
  for (const principal of [as("pm", { shipping: "edit" }), as("storekeeper", { shipping_goods: "edit" }), as("admin", {})]) {
    expect(section(principal, "Менеджмент")).not.toContain("Данные отправок");
  }
  expect(NAV.some((item) => item.label === "Данные отправок")).toBe(false);
  expect(isSection("shipdata")).toBe(false);
  expect(sectionOfTab("shipdata", null)).toBe("intake");
  expect(ALIAS_PARAMS.shipdata).toEqual({ filter: "gaps" });
  expect(section(as("pm", { shipping: "edit" }), "Склад")).toContain("Приёмка с производства");
  expect(section(as("storekeeper", { shipping_goods: "edit" }), "Склад")).toContain("Приёмка с производства");
});

it("owner 28.10: the tabs of «Снабжение» are menu items in the order of doing, each opening its own ?tab=", () => {
  const items = visibleBlocks(as("tech_lead", TECH_LEAD)).find((block) => block.title === "Снабжение")!.items;
  expect(items.map((item) => [item.id, item.tab])).toEqual([
    ["newrequest", undefined], ["procurement", "today"], ["procurement", "requests"], ["procurement", "rfq"],
    ["procurement", "buy"], ["procurement", "orders"], ["primarydocs", undefined], ["procurement", "stats"],
  ]);
});

it("maps an address tab to the menu item that stays lit", () => {
  expect(procurementMenuTab("rfq", false)).toBe("rfq");
  expect(procurementMenuTab("kpi", false)).toBe("stats");
  expect(procurementMenuTab("sheet", true)).toBe("stats");
  expect(procurementMenuTab(null, false)).toBe("today");
  expect(procurementMenuTab("today", true)).toBe("stats"); // a reader has no «Сегодня»
  expect(procurementMenuTab("nonsense", true)).toBe("stats");
});

it("opens the printer equipment entry for warehouse users and redirects the former designer section",()=>{
  const keeper=as("operator",{warehouse:"edit"});
  expect(visibleNav(keeper).some(item=>item.id==="machines")).toBe(true);
  expect(sectionOfTab("labeldesigner",null)).toBe("machines");
});

afterEach(() => window.history.replaceState({}, "", "/"));

it("openSection opens the section with its own parameters only (SHELL-16)", () => {
  window.history.replaceState({}, "", "/?section=procurement&tab=rfq&rfq=r1&block=supply");
  openSection("receiving");
  expect(window.location.search).toBe("?section=receiving");
  openSection("procurement", { tab: "orders", order: "З-1" });
  expect(new URLSearchParams(window.location.search).get("rfq")).toBeNull();
  expect(Object.fromEntries(new URLSearchParams(window.location.search))).toEqual({ section: "procurement", tab: "orders", order: "З-1" });
});

it("setUrlParam writes a view into the address without a history step; the default view keeps it short", () => {
  window.history.replaceState({}, "", "/?section=intake");
  const before = window.history.length;
  setUrlParam("view", "data", "board");
  expect(window.location.search).toBe("?section=intake&view=data");
  setUrlParam("view", "board", "board");
  expect(window.location.search).toBe("?section=intake");
  expect(window.history.length).toBe(before);
});

it("useUrlChoice reads the tab from the address, writes it back and follows Back (SHELL-21)", () => {
  window.history.replaceState({}, "", "/?section=card&tab=documents");
  const { result } = renderHook(() => useUrlChoice("tab", ["overview", "documents", "skills"] as const, "overview"));
  expect(result.current[0]).toBe("documents");
  act(() => result.current[1]("skills"));
  expect(window.location.search).toBe("?section=card&tab=skills");
  act(() => result.current[1]("overview"));
  expect(window.location.search).toBe("?section=card");
  act(() => {
    window.history.replaceState({}, "", "/?section=card&tab=nonsense");
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  expect(result.current[0]).toBe("overview");
});

// RD5a «Моя работа»: the person's screens follow their edit rights only (the level seeds of identity/domain.py LEVEL_SEED).
const FILE = { ...OWN, print: "edit", eqsetup: "edit" } as const;
it.each([
  ["superadmin", as("superadmin", {}), ["staff", "access", "operations"]],
  ["storekeeper", as("storekeeper", { ...FILE, projects: "view", erpref: "view", procurement: "view", receiving: "edit", warehouse: "edit",
    fulfillment: "edit", handout: "edit", shipping: "view", shipping_goods: "edit" }), ["receiving", "stock", "kitting", "intake"]],
  ["storekeeper on the foreman level", as("foreman", { ...FOREMAN, ...FILE }), ["receiving", "stock", "kitting", "intake"]],
  ["ОТК on the foreman level", as("foreman", { ...FOREMAN, quality: "edit" }), ["quality", "registry", "references:ob_measuring"]],
  ["operator", as("operator", { ...OPERATOR, ...FILE }), ["myops", "machines"]],
  ["technologist", as("tech_lead", { ...TECH_LEAD, ...FILE }), ["techcards", "projects", "references"]],
  ["manager", as("pm", { ...FILE, projects: "edit", techcards: "view", production: "view", erpref: "view", requests: "edit",
    procurement: "view", warehouse: "view", shipping: "edit", shipping_goods: "view" }), ["projects", "prodplan", "intake"]],
  ["buyer", as("commercial", { procurement: "edit", requests: "edit" }), ["procurement:today", "procurement:requests", "procurement:orders"]],
  ["a reader of everything", as("commercial", { projects: "view", warehouse: "view", production: "view" }), []],
] as const)("«Моя работа» of the %s", (_name, person, keys) => {
  expect(myWork(person).map(navKey)).toEqual(keys);
});

it("«Моя работа» names a tab item by its tab", () => {
  const items = myWork(as("foreman", { ...FOREMAN, quality: "edit" }));
  expect(items.map((item) => item.label)).toEqual(["ОТК", "Реестр изделий", "Средства измерений"]);
  expect(myWork(as("commercial", { procurement: "edit" }))[0].label).toBe("Сегодня");
});

// «Моя работа» по отделу сотрудника: тот же уровень и те же права, другая работа.
const inDepartment = (person: Principal, department: string): Principal => ({ ...person, user: { ...person.user, department } });
it.each([
  ["Склад", "foreman", FOREMAN, ["receiving", "stock", "kitting", "intake"]],
  ["Производственный отдел", "foreman", FOREMAN, ["production", "myops", "machines"]],
  ["Отдел технического контроля (ОТК)", "foreman", FOREMAN, ["quality", "registry", "references:ob_measuring"]],
  ["Отдел снабжения", "tech_lead", TECH_LEAD, ["procurement:today", "procurement:requests", "procurement:orders", "primarydocs"]],
  ["Технический отдел", "tech_lead", TECH_LEAD, ["techcards", "projects", "references"]],
  ["Монтажный отдел", "operator", OPERATOR, ["myops", "machines"]],
] as const)("«Моя работа» отдела «%s» на уровне %s", (department, level, matrix, keys) => {
  const person = inDepartment(as(level, { ...matrix, ...FILE }), department);
  expect(myWork(person).map(navKey)).toEqual(keys);
  expect(worksByDepartment(person)).toBe(true);
});

it("a storekeeper and a master on one level get different «Моя работа»; an unknown department and full access change nothing", () => {
  const level = as("foreman", { ...FOREMAN, ...FILE });
  expect(myWork(inDepartment(level, "Склад")).map(navKey)).not.toEqual(myWork(inDepartment(level, "Производственный отдел")).map(navKey));
  expect(myWork(inDepartment(level, "КБ")).map(navKey)).toEqual(myWork(level).map(navKey));
  expect(worksByDepartment(inDepartment(level, "КБ"))).toBe(false);
  const admin = inDepartment(as("admin", {}), "Склад");
  expect(myWork(admin).map(navKey)).toEqual(["staff", "access", "operations"]);
  expect(worksByDepartment(admin)).toBe(false);
});

it("«Моя работа» отдела never holds a screen the person may not open", () => {
  const buyerReader = inDepartment(as("commercial", { projects: "view", warehouse: "view", production: "view" }), "Склад");
  const open = new Set(visibleNav(buyerReader).map(navKey));
  expect(myWork(buyerReader).every((item) => open.has(navKey({ ...item, tab: undefined })) || open.has(navKey(item)))).toBe(true);
  // Reader of procurement: no «Сегодня» tab; a department with nothing open falls back to the rights (here: nothing).
  expect(myWork(inDepartment(as("commercial", {}), "Отдел снабжения"))).toEqual([]);
  expect(myWork(inDepartment(as("commercial", { procurement: "view" }), "Отдел снабжения")).some((item) => item.tab === "today")).toBe(false);
});

// Отделы, как они сейчас на проде: каждый — своя строка; прочие и пустой отдел — по правам, как раньше.
it.each([
  ["Монтажный отдел", ["myops", "machines"], true],
  ["Производственный отдел", ["production", "myops", "machines"], true],
  ["Отдел снабжения", ["procurement:today", "procurement:requests", "procurement:orders", "primarydocs"], true],
  ["Склад", ["receiving", "stock", "kitting", "intake"], true],
  ["Отдел технического контроля", ["quality", "registry", "references:ob_measuring"], true],
  ["Отдел качества", ["quality", "registry", "references:ob_measuring"], true],
] as const)("отдел «%s» из реальных названий выбирает свой набор", (department, keys, byDepartment) => {
  const person = inDepartment(as("tech_lead", { ...FOREMAN, ...TECH_LEAD, ...FILE }), department);
  expect(myWork(person).map(navKey).slice(0, keys.length)).toEqual(keys);
  expect(worksByDepartment(person)).toBe(byDepartment);
});

it.each(["Руководящий состав", "Административный отдел", "Отдел продаж", "Маркетинг", "Бухгалтерия", "Отдел финансового контроля", ""])(
  "отдел «%s» не из таблицы: «Моя работа» по правам, как раньше", (department) => {
    const level = as("foreman", { ...FOREMAN, ...FILE });
    expect(worksByDepartment(inDepartment(level, department))).toBe(false);
    expect(myWork(inDepartment(level, department)).map(navKey)).toEqual(myWork(level).map(navKey));
  });

it("turns every write off while «Смотреть как сотрудник» is on, and back on after it", () => {
  const edit = as("foreman", { production: "edit", warehouse: "edit", myops: "edit" });
  const viewing = { ...edit, viewing: { viewer: { id: "v", name: "Админ" }, until: null } };
  for (const section of ["production", "warehouse", "myops"]) {
    expect(canWrite(edit, section)).toBe(true);
    expect(canWrite(viewing, section)).toBe(false);
    // The rights themselves (menu, «Моя работа») do not change in the view.
    expect(canAct(viewing, section)).toBe(true);
  }
  expect(canWrite({ ...viewing, viewing: null }, "production")).toBe(true);
  expect(canWrite(as("admin", {}), "production")).toBe(true);
  expect(canWrite({ ...as("admin", {}), viewing: viewing.viewing }, "production")).toBe(false);
});
