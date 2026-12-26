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
}
interface CustomerRecord { id: string; main: boolean; archived_at: string | null; version: number }
export interface CustomerAddress extends CustomerRecord { text: string; consignee: string; comment: string }
export interface CustomerContact extends CustomerRecord { person: string; phone: string; address_id: string | null }
export interface CustomerShipment { id: string; number: string; status: string; shipped_at: string | null; created_at: string | null }

export interface Customer {
  id: string; version: number; name: string; inn: string | null; kpp: string | null; comment: string;
  default_terms: "САМОВЫВОЗ" | "ДОСТАВКА ТК" | null; default_carrier: string;
  verified_at: string | null; verified_by: string; archived_at: string | null; names: string[]; projects: string[];
  /** Сервер без этих полей (прежний ответ) — null: на экране «—», а не ноль. */
  shipments_count: number | null; last_shipped_at: string | null;
  /** Сами отправки приходят с карточкой и ответами команд; в списке их нет — null. */
  shipments: CustomerShipment[] | null;
  address_records: CustomerAddress[]; contact_records: CustomerContact[];
  unsorted: CustomerValue[]; sorted: CustomerValue[];
}
export interface CustomerAnswer { customer: Customer; notice: string | null }
export interface CustomerEvent { id: string; event_type: string; actor: string; occurred_at: string; details: Record<string, unknown> }
export interface CustomerHistory { events: CustomerEvent[]; more: boolean }
/** Название на проектах и отправках, за которым нет действующего заказчика. `name` уходит в команды ровно таким, как пришло. */
export interface LooseName {
  name: string; projects: string[]; shipments: number; last_used_at: string | null;
  /** unknown, ambiguous, archived, other_inn; незнакомая причина читается как «нет в справочнике». */
  reason: string; candidates: Array<{ id: string; name: string }>;
}
/** Заказчик справочника для карточки проекта или отправки; его нет — название с проекта и почему. */
export interface ProjectCustomer { customer: Customer | null; name: string; reason: string | null }
export type Fields = Record<string, string | boolean | null>;

const EMPTY = {
  version: 1, inn: null, kpp: null, comment: "", default_terms: null, default_carrier: "", verified_at: null, verified_by: "", archived_at: null,
  names: [], projects: [], shipments_count: null, last_shipped_at: null, shipments: null, address_records: [], contact_records: [], unsorted: [], sorted: [],
};
/** Ответ сервера любой прошлой версии: недостающие поля — пустые. */
const read = (raw: Partial<Customer> & { id: string; name: string }): Customer => ({ ...EMPTY, ...raw });

const URL = "/api/shipping/customers";
const PATHS: Record<RecordKind, string> = { address: "addresses", contact: "contacts" };
const at = (id: string) => `${URL}/${encodeURIComponent(id)}`;

async function command(path: string, body: Record<string, unknown>, method = "POST"): Promise<CustomerAnswer> {
  const answer = await api<{ customer: Customer; notice?: string | null }>(path, { method, body: JSON.stringify(body) });
  return { customer: read(answer.customer), notice: answer.notice || null };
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
  names: async (): Promise<LooseName[]> => {
    try {
      return ((await api<{ names?: LooseName[] }>(`${URL}/names-without-customer`)).names ?? []).map((item) => ({ ...item, projects: item.projects ?? [], candidates: item.candidates ?? [] }));
    } catch (reason) {
      if (reason instanceof ApiError && (reason.status === 404 || reason.status === 422)) return [];
      throw reason;
    }
  },
  fromName: (source: string, fields: Fields) => command(`${URL}/from-name`, { source, ...fields }),
  claimName: (customer: string, source: string) => command(`${at(customer)}/names`, { source }),
  create: (fields: Fields) => command(URL, fields),
  edit: (customer: Customer, fields: Fields) => command(at(customer.id), { version: customer.version, ...fields }, "PUT"),
  archive: (customer: Customer, archived: boolean) => command(`${at(customer.id)}/${archived ? "archive" : "restore"}`, { version: customer.version }),
  addRecord: (customer: Customer, kind: RecordKind, fields: Fields) => command(`${at(customer.id)}/${PATHS[kind]}`, fields),
  editRecord: (customer: Customer, kind: RecordKind, record: CustomerRecord, fields: Fields) =>
    command(`${at(customer.id)}/${PATHS[kind]}/${record.id}`, { version: record.version, ...fields }, "PUT"),
  mainRecord: (customer: Customer, kind: RecordKind, record: CustomerRecord) =>
    command(`${at(customer.id)}/${PATHS[kind]}/${record.id}/main`, { version: record.version, main: true }),
  archiveRecord: (customer: Customer, kind: RecordKind, record: CustomerRecord, archived: boolean) =>
    command(`${at(customer.id)}/${PATHS[kind]}/${record.id}/${archived ? "archive" : "restore"}`, { version: record.version }),
  /** «Добавить в справочник» (у ТК — ТК заказчика по умолчанию). `main` действует, только пока основного нет. */
  addValue: (customer: Customer, value: CustomerValue, fields: Fields = {}) =>
    command(`${at(customer.id)}/values/${value.id}/add`, { version: value.version, ...(value.kind === "carrier" ? {} : { [value.kind]: { main: true, ...fields } }) }),
  sameValue: (customer: Customer, value: CustomerValue, record: string) =>
    command(`${at(customer.id)}/values/${value.id}/same`, { version: value.version, record_id: record }),
  hideValue: (customer: Customer, value: CustomerValue) => command(`${at(customer.id)}/values/${value.id}/hide`, { version: value.version }),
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
