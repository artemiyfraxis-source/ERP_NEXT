import { api, ApiError } from "./api";
import { innValid } from "./purchasingDirectoryApi";
import { OUR_INN } from "./purchasingUpdApi";

/* Справочник заказчиков (0279): запись ведёт человек, накопленное из карточек и отправок — сырьё для разбора (`unsorted`).
   Каждая команда отвечает заказчиком целиком и замечанием сервера (`notice`); версия записи — в каждой правке. */

export type RecordKind = "address" | "contact";
export type ValueKind = RecordKind | "carrier";
export type ValueDecision = "added" | "same" | "hidden";

export interface CustomerValue {
  id: string; kind: ValueKind; value: string; extra: string; uses: number; last_project: string; last_used_at: string | null;
  decision: ValueDecision | null; record_id: string | null; decided_at: string | null; decided_by: string; version: number;
  /** Что ERP предлагает сделать с неразобранным; прежний сервер не предлагает ничего. */
  proposal?: ValueProposal | null;
}
/** `decision` нет — решает человек, `why` говорит, что проверить; `record_id` / `value_id` — на какую запись (или значение, которое
 *  добавят этим же сохранением) похоже. */
export interface ValueProposal { decision: ValueDecision | null; why: string; record_id: string | null; value_id: string | null }
/** Решение о значении в общем сохранении: у «то же, что» — запись справочника или значение, которое добавляют тем же сохранением. */
export interface SortDecision {
  value_id: string; version: number; decision: ValueDecision; record_id?: string; as_value?: string; address?: Fields; contact?: Fields;
}
/** У кого из действующих есть неразобранное — по порядку реестра; `total` — всего действующих. */
export interface UnsortedQueue { total: number; customers: Array<{ id: string; name: string; unsorted: number }> }
interface CustomerRecord { id: string; main: boolean; archived_at: string | null; version: number }
export interface CustomerAddress extends CustomerRecord { text: string; consignee: string; comment: string }
export interface CustomerContact extends CustomerRecord { person: string; phone: string; address_id: string | null }
export interface CustomerShipment { id: string; number: string; status: string; shipped_at: string | null; created_at: string | null }

export interface Customer {
  id: string; version: number; name: string; inn: string | null; kpp: string | null; comment: string;
  default_terms: "САМОВЫВОЗ" | "ДОСТАВКА ТК" | null; default_carrier: string;
  verified_at: string | null; verified_by: string; archived_at: string | null; names: string[]; projects: string[];
  /** Как называют или называли, кроме нынешнего, и проекты с этим написанием; null — прежний сервер. */
  former_names: Array<{ name: string; projects: string[] }> | null;
  /** Сервер без этих полей (прежний ответ) — null: на экране «—», а не ноль. */
  shipments_count: number | null; last_shipped_at: string | null;
  /** Сами отправки приходят с карточкой и ответами команд; в списке их нет — null. */
  shipments: CustomerShipment[] | null;
  address_records: CustomerAddress[]; contact_records: CustomerContact[];
  unsorted: CustomerValue[]; sorted: CustomerValue[];
  /** Видны у него, но записаны за архивным: вернут того — уйдут к нему. Отдать насовсем — `claimName` с этими проектами. */
  lent: LentProjects[];
  /** С кем эту карточку объединили: она в архиве насовсем. Поля нет — прежний сервер объединять не умеет. */
  merged_into?: NamedCustomer | null;
}
/** Что перейдёт во время объединения: `moved` — добавится, `same` — уже есть и станет одной записью. */
export interface MovedTexts { moved: string[]; same: string[] }
/** Вопрос «Объединить?»: считает сервер, ничего не записывая. `token` — его отпечаток, уходит с нажатием. */
export interface MergeQuestion {
  source: NamedCustomer; target: string; addresses: MovedTexts; contacts: MovedTexts; carriers: MovedTexts; unsorted: MovedTexts;
  names: string[]; projects: string[]; shipments: string[]; paper: number; requisites: string[]; stays: string[]; notice: string | null; token: string;
}
export interface LentProjects { customer_id: string; name: string; source: string; projects: string[] }
/** Чем отменить «это тот же, что…»: название целиком (`projects` — null) или только эти проекты. */
export interface NameUndo { source: string; projects: string[] | null }
export interface CustomerAnswer { customer: Customer; notice: string | null; undo?: NameUndo | null }
export interface CustomerEvent { id: string; event_type: string; actor: string; occurred_at: string; details: Record<string, unknown> }
export interface CustomerHistory { events: CustomerEvent[]; more: boolean }
/** Название на проектах и отправках, за которым нет действующего заказчика. `name` уходит в команды ровно таким, как пришло. */
export interface LooseName {
  name: string; projects: string[]; shipments: number; last_used_at: string | null;
  /** unknown, ambiguous, archived, other_inn, another_inn; незнакомая причина читается как «нет в справочнике». */
  reason: string; candidates: NamedCustomer[];
  /** Действующие с похожим названием, ближайшие первыми: считает сервер, один расчёт на список, окно выбора и форму. */
  similar: NamedCustomer[];
}
export interface NamedCustomer { id: string; name: string }
/** «Не заказчик»: название убрано из списка; `id` — чем вернуть. */
export interface DismissedName { id: string; name: string; projects: string[]; shipments: number; last_used_at: string | null; decided_at: string | null; decided_by: string }
/** `dismissed` — null: сервер решения «не заказчик» не знает, и предлагать его нечем. */
export interface NamesAnswer { names: LooseName[]; dismissed: DismissedName[] | null }
/** Заказчик справочника для карточки проекта или отправки; его нет — название с проекта и почему. */
export interface ProjectCustomer { customer: Customer | null; name: string; reason: string | null }
export type Fields = Record<string, string | boolean | null>;

const EMPTY = {
  version: 1, inn: null, kpp: null, comment: "", default_terms: null, default_carrier: "", verified_at: null, verified_by: "", archived_at: null,
  names: [], former_names: null, projects: [], shipments_count: null, last_shipped_at: null, shipments: null, address_records: [], contact_records: [], unsorted: [], sorted: [], lent: [],
};
/** Номера проектов по порядку: 950К.2 раньше 950К.10. */
const inOrder = (projects: string[] | undefined) => [...(projects ?? [])].sort((a, b) => a.localeCompare(b, "ru", { numeric: true }));
/** Ответ сервера любой прошлой версии: недостающие поля — пустые. */
const read = (raw: Partial<Customer> & { id: string; name: string }): Customer => ({ ...EMPTY, ...raw, projects: inOrder(raw.projects),
  former_names: raw.former_names?.map((item) => ({ ...item, projects: inOrder(item.projects) })) ?? null,
  lent: (raw.lent ?? []).map((item) => ({ ...item, projects: inOrder(item.projects) })) });

const URL = "/api/shipping/customers";
const PATHS: Record<RecordKind, string> = { address: "addresses", contact: "contacts" };
const at = (id: string) => `${URL}/${encodeURIComponent(id)}`;

async function command(path: string, body: Record<string, unknown>, method = "POST"): Promise<CustomerAnswer> {
  const answer = await api<{ customer: Customer; notice?: string | null; undo?: NameUndo | null }>(path, { method, body: JSON.stringify(body) });
  return { customer: read(answer.customer), notice: answer.notice || null, undo: answer.undo ?? null };
}

export const customersApi = {
  /** Все, архивные тоже: реестр сам показывает их отдельным отбором. */
  list: async () => ((await api<{ customers?: Customer[] }>(`${URL}?archived=true`)).customers ?? []).map(read),
  get: async (id: string) => read((await api<{ customer: Customer }>(at(id))).customer),
  history: async (id: string): Promise<CustomerHistory> => {
    const answer = await api<Partial<CustomerHistory>>(`${at(id)}/history`);
    return { events: answer.events ?? [], more: Boolean(answer.more) };
  },
  /** Чьи адреса и получателей предлагать; прежний сервер этого не знает — null. */
  ofProject: async (project: string, name = ""): Promise<ProjectCustomer | null> => {
    try {
      const answer = await api<Partial<ProjectCustomer>>(`${URL}/of-project?${new URLSearchParams({ project, ...(name ? { name } : {}) })}`);
      return { customer: answer.customer ? read(answer.customer) : null, name: answer.name ?? "", reason: answer.reason ?? null };
    } catch (reason) {
      if (reason instanceof ApiError && (reason.status === 404 || reason.status === 422)) return null;
      throw reason;
    }
  },
  /** Сервер без этого списка (прежний) отвечает 404 или 422 — тогда и показывать нечего. */
  names: async (): Promise<NamesAnswer> => {
    try {
      const answer = await api<Partial<NamesAnswer>>(`${URL}/names-without-customer`);
      return {
        names: (answer.names ?? []).map((item) => ({ ...item, projects: inOrder(item.projects), candidates: item.candidates ?? [], similar: item.similar ?? [] })),
        dismissed: answer.dismissed?.map((item) => ({ ...item, projects: inOrder(item.projects) })) ?? null,
      };
    } catch (reason) {
      if (reason instanceof ApiError && (reason.status === 404 || reason.status === 422)) return { names: [], dismissed: null };
      throw reason;
    }
  },
  /** Кто с похожим названием уже есть. Подсказка заведению не помеха: сервер её не знает или не ответил — пусто. */
  similar: async (name: string): Promise<NamedCustomer[]> => {
    try { return (await api<{ customers?: NamedCustomer[] }>(`${URL}/similar?${new URLSearchParams({ name })}`)).customers ?? []; } catch { return []; }
  },
  dismissName: async (source: string) => (await api<{ dismissed: DismissedName }>(`${URL}/names-without-customer/dismiss`, { method: "POST", body: JSON.stringify({ source }) })).dismissed,
  reopenName: (id: string) => api<unknown>(`${URL}/names-without-customer/${encodeURIComponent(id)}/reopen`, { method: "POST" }),
  fromName: (source: string, fields: Fields) => command(`${URL}/from-name`, { source, ...fields }),
  /** `projects` — только эти: название подходит нескольким или проекты записаны за архивным. */
  claimName: (customer: string, source: string, projects?: string[]) => command(`${at(customer)}/names`, { source, ...(projects ? { projects } : {}) }),
  /** Отмена «это тот же, что…»: проекты уходят туда, где были. */
  releaseName: (customer: string, undo: NameUndo) => command(`${at(customer)}/names/remove`, { source: undo.source, ...(undo.projects ? { projects: undo.projects } : {}) }),
  mergeQuestion: async (customer: string, other: string) => {
    const { question } = await api<{ question: MergeQuestion }>(`${at(customer)}/merge?${new URLSearchParams({ other })}`);
    return { ...question, projects: inOrder(question.projects) };
  },
  /** Объединить: ответ — остающаяся, `merged` — вторая, уже в архиве. */
  merge: async (customer: string, asked: MergeQuestion): Promise<CustomerAnswer & { merged: Customer }> => {
    const answer = await api<{ customer: Customer; merged: Customer; notice?: string | null }>(`${at(customer)}/merge`, { method: "POST", body: JSON.stringify({ other: asked.source.id, token: asked.token }) });
    return { customer: read(answer.customer), merged: read(answer.merged), notice: answer.notice || null };
  },
  create: (fields: Fields) => command(URL, fields),
  edit: (customer: Customer, fields: Fields) => command(at(customer.id), { version: customer.version, ...fields }, "PUT"),
  archive: (customer: Customer, archived: boolean) => command(`${at(customer.id)}/${archived ? "archive" : "restore"}`, { version: customer.version }),
  addRecord: (customer: Customer, kind: RecordKind, fields: Fields) => command(`${at(customer.id)}/${PATHS[kind]}`, fields),
  editRecord: (customer: Customer, kind: RecordKind, record: CustomerRecord, fields: Fields) =>
    command(`${at(customer.id)}/${PATHS[kind]}/${record.id}`, { version: record.version, ...fields }, "PUT"),
  mainRecord: (customer: Customer, kind: RecordKind, record: CustomerRecord) =>
    command(`${at(customer.id)}/${PATHS[kind]}/${record.id}/main`, { version: record.version, main: true }),
  /** `nextMain` — кто станет основным вместо убираемого основного. */
  archiveRecord: (customer: Customer, kind: RecordKind, record: CustomerRecord, archived: boolean, nextMain?: string) =>
    command(`${at(customer.id)}/${PATHS[kind]}/${record.id}/${archived ? "archive" : "restore"}`, { version: record.version, ...(nextMain ? { next_main: nextMain } : {}) }),
  /** «Сохранить разбор»: все решения одной операцией — отказано в одном, не записано ни одного. */
  sortValues: (customer: Customer, decisions: SortDecision[]) => command(`${at(customer.id)}/values/sort`, { decisions }),
  /** Следующий неразобранный — подсказка: сервер её не знает или не ответил — null. */
  unsorted: async (): Promise<UnsortedQueue | null> => {
    try {
      const answer = await api<Partial<UnsortedQueue>>(`${URL}/unsorted`);
      return answer.customers ? { total: answer.total ?? 0, customers: answer.customers } : null;
    } catch { return null; }
  },
  returnValue: (customer: Customer, value: CustomerValue) => command(`${at(customer.id)}/values/${value.id}/return`, { version: value.version }),
};

/** «Самовывоз» и как его ещё пишут — способ доставки: ни адресом, ни получателем, ни ТК сервер его не запишет (`_PICKUP`). */
const PICKUP = /(?<![\p{L}\d_])(?:само\s?вывоз|сами\s+(?:приедут|заберут|заедут|забирают)|(?:приедут|заберут|заедут)\s+сами|заберём\s+сами)/iu;
export const isPickupText = (text: string) => PICKUP.test(text);

/** ИНН, вписанный в название на проекте (с неверными контрольными цифрами и наш собственный — всё равно что нет), и само
 *  название без него — как их читает сервер (`matching_inn`, `clean_name`). */
const INN_TEXT = /[,;(]?\s*(?<![\p{L}\d_])инн[\s:№#.=]*(\d{10}(?:\d{2})?)(?!\d)\)?/iu;
export const innInName = (name: string) => { const inn = INN_TEXT.exec(name)?.[1] ?? ""; return innValid(inn) && inn !== OUR_INN ? inn : ""; };
export const nameWithoutInn = (name: string) => name.replace(INN_TEXT, "").replace(/\s+/g, " ").replace(/^[\s,;]+|[\s,;]+$/g, "");

export const contactText = (contact: { person: string; phone: string }) => [contact.person, contact.phone].filter(Boolean).join(", ");
export const valueText = (value: CustomerValue) => [value.value, value.extra].filter(Boolean).join(", ");
/** Текст записи справочника — для «то же, что …» и истории. */
export function recordText(customer: Customer, id: string | null): string {
  const address = customer.address_records.find((item) => item.id === id);
  if (address) return address.text;
  const contact = customer.contact_records.find((item) => item.id === id);
  return contact ? contactText(contact) : "";
}
