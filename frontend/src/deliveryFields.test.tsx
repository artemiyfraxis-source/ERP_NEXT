import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { DELIVERY_FIELD_LABELS, DeliveryFields, type DeliveryDraft } from "./deliveryFields";
import { DELIVERY_FIELDS, type ItemAddressee, type ProjectAddressee } from "./api";
import { ItemDeliveryWindow, ProjectDataWindow } from "./ProjectData";

afterEach(() => cleanup());

const draft: DeliveryDraft = { receiver: "ООО", contact: "Иван", phone: "+7 900 555-01-91", shipping_point: "Тула", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" };
const LABELS = ["Организация", "Получатель", "Телефон", "Адрес доставки", "Способ доставки", "Перевозчик", "Тип УПД"];

function Host({ initial = draft, stored }: { initial?: DeliveryDraft; stored?: Partial<DeliveryDraft> }) {
  const [values, setValues] = useState(initial);
  return <DeliveryFields values={values} stored={stored} onChange={(patch) => setValues({ ...values, ...patch })} />;
}

it("одни слова и один порядок полей доставки", () => {
  expect(Object.values(DELIVERY_FIELD_LABELS)).toEqual(LABELS);
  render(<Host />);
  expect(screen.getAllByRole("textbox", { hidden: false }).concat(screen.getAllByRole("combobox")).map((element) => element.getAttribute("aria-label")).sort())
    .toEqual([...LABELS].sort());
});

it("телефон-мусор — сообщение под полем; сохранённый старый номер молчит, пока его не меняют", () => {
  render(<Host initial={{ ...draft, phone: "Самовывоз" }} stored={{ phone: "Самовывоз" }} />);
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "12-34" } });
  expect(screen.getByRole("alert")).toHaveTextContent("Телефон: 10 цифр после +7");
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "8 (900) 555 01 91" } });
  fireEvent.blur(screen.getByLabelText("Телефон"));
  expect(screen.getByLabelText("Телефон")).toHaveValue("+7 900 555-01-91");
  expect(screen.queryByRole("alert")).toBeNull();
});

it("перевозчик — только при «Доставка ТК»; «Самовывоз» ставит перевозчика сам", () => {
  const changes: Array<Partial<DeliveryDraft>> = [];
  render(<DeliveryFields values={draft} onChange={(patch) => changes.push(patch)} />);
  fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value: "САМОВЫВОЗ" } });
  expect(changes[0]).toEqual({ terms: "САМОВЫВОЗ", carrier: "Самовывоз" });
  cleanup();
  render(<Host initial={{ ...draft, terms: "САМОВЫВОЗ", carrier: "Самовывоз" }} />);
  expect(screen.queryByLabelText("Перевозчик")).toBeNull();
});

const item: ItemAddressee = { project: "591К.3", item_index: "КБ1", version: 1, name: "Жгут", overrides: {}, updated_by: "", updated_at: null,
  effective: { receiver: "ООО", contact: "Иван", phone: "+7 900 555-01-91", shipping_point: "Тула", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" },
  provenance: Object.fromEntries(DELIVERY_FIELDS.map((key) => [key, "project"])) as ItemAddressee["provenance"] };

it("«Доставка КБ» и данные проекта спрашивают то же теми же словами", () => {
  render(<ItemDeliveryWindow project="591К.3" items={[item]} onSaved={vi.fn()} close={vi.fn()} />);
  const itemLabels = LABELS.filter((label) => screen.queryByLabelText(label));
  cleanup();
  render(<ProjectDataWindow project="591К.3" customer="" stored={{ ...item.effective, project: "591К.3", version: 1 } as unknown as ProjectAddressee} canManage close={vi.fn()} onSaved={vi.fn()} />);
  const projectLabels = LABELS.filter((label) => screen.queryByLabelText(label));
  expect(itemLabels).toEqual(LABELS);
  expect(projectLabels).toEqual(LABELS);
});
