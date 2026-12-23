import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ReceivingPage } from "./ReceivingPage";
import type { ReceivingLine } from "./api";

const line: ReceivingLine = {
  id: "20000000-0000-0000-0000-000000000001",
  legacy_id: "SM-20260921-01",
  status: "В пути",
  version: 2,
  warehouse: "ЦАР",
  article: "CON-001",
  series: "",
  name: "Разъём",
  item_type: "Комплектующие",
  purpose: "FRX.001",
  supplier: "ООО Поставка",
  ordered_quantity: "10",
  unit: "шт",
  quality_document_required: false,
  shipping_document_url: null,
  quality_document_url: null,
  document_quantity: null,
  fact_quantity: null,
  expiry_date: null,
  disposition: null,
  verdict: null,
  nonconformities: [],
  accepted_quantity: null,
  backorder_quantity: "0",
  grn: null,
  package: "",
  storage_location: null,
  inspector: null,
  warehouse_event_emitted: false,
  inspected_on: null,
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

const isQueue = (path: string) => path === "/api/receiving" || path.startsWith("/api/receiving?");

/** Столбцы «ID» и «Назначение» скрыты по умолчанию; остальные тесты ищут строки по ID. */
beforeEach(() => { localStorage.setItem("erp-table:receiving-v3", JSON.stringify({ hidden: [], sort: null, preset: "" })); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear(); window.history.replaceState(null, "", "/"); });

/** Очередь — таблица; карточка строки (ВК, размещение, акты) открывается окном по клику на строку. */
async function openRow(legacyId = "SM-20260921-01") {
  fireEvent.click(await screen.findByText(legacyId));
}

it("submits document URLs and optimistic version without browser-owned presence flags", async () => {
  let inspection: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [line] });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  fireEvent.change(await screen.findByLabelText("Документ УПД/М-15"), {
    target: { value: "https://files.test/upd.pdf" },
  });
  fireEvent.change(screen.getByLabelText("Партия поставщика"), {
    target: { value: "LOT-2409" },
  });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /^(Принять \d|Провести контроль)/ }));

  await waitFor(() => expect(inspection).toEqual(expect.objectContaining({
    version: 2,
    fact_quantity: "10",
    document_quantity: "10",
    shipping_document_url: "https://files.test/upd.pdf",
    series: "LOT-2409",
  })));
  expect(inspection).not.toHaveProperty("has_shipping_document");
  expect(inspection).not.toHaveProperty("quality_document_present");
  expect(inspection).toEqual(expect.objectContaining({ historical: false, document_date: null }));
});

it("submits the incoming control without a УПД — it can come later by ЭДО", async () => {
  let inspection: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/receiving") return json({ lines: [line] });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  const upd = await screen.findByLabelText("Документ УПД/М-15") as HTMLInputElement;
  expect(upd.required).toBe(false);
  expect(screen.getByLabelText("№ УПД/М-15")).toHaveAttribute("placeholder", "можно позже, по ЭДО");
  expect(screen.queryByText(/уйдёт в «Ожидание»/)).toBeNull();
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /^(Принять \d|Провести контроль)/ }));

  await waitFor(() => expect(inspection).toEqual(expect.objectContaining({ version: 2, shipping_document_url: null })));
});

it("shows the «УПД не приложен» note on an accepted line", async () => {
  const accepted = { ...line, status: "Принято", verdict: "Годен", grn: "FRX.26.0000001", shipping_document_note: "УПД не приложен — придёт по ЭДО" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [accepted], next_cursor: null }));

  render(<ReceivingPage />);
  expect(await screen.findByText("ждём по ЭДО")).toBeTruthy();
  await openRow();
  expect(await screen.findByText("УПД не приложен — придёт по ЭДО")).toBeTruthy();
});

it("sends the УПД date for a historical receipt so the verdict uses it", async () => {
  let inspection: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [line] });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  fireEvent.change(await screen.findByLabelText("Документ УПД/М-15"), {
    target: { value: "https://files.test/upd.pdf" },
  });
  expect(screen.getByLabelText("Дата УПД/М-15")).not.toBeRequired();
  fireEvent.click(screen.getByLabelText("Историческая приёмка: срок годности сверяется с датой УПД"));
  fireEvent.change(screen.getByLabelText("Дата УПД/М-15"), { target: { value: "2026-02-10" } });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /^(Принять \d|Провести контроль)/ }));

  await waitFor(() => expect(inspection).toEqual(expect.objectContaining({
    historical: true,
    document_date: "2026-02-10",
  })));
});

it("sends the weighed mass and prefills the sample it was weighed with on repeated control", async () => {
  let inspection: Record<string, unknown> | undefined;
  const weighed = { ...line, mass_fields: { mass_1: "", mass_10: "", mass_100: "0.123" } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [weighed] });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line: weighed });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  expect(await screen.findByLabelText("Масса 100 шт, г")).toHaveValue("0.123");
  fireEvent.change(screen.getByLabelText("Масса 10 шт, г"), { target: { value: "0,5" } });
  fireEvent.change(screen.getByLabelText("Документ УПД/М-15"), { target: { value: "https://files.test/upd.pdf" } });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /^(Принять \d|Провести контроль)/ }));

  await waitFor(() => expect(inspection).toEqual(expect.objectContaining({
    mass_1: "", mass_10: "0,5", mass_100: "0.123",
  })));
});

it("keeps persisted documents and manual defects during repeated control", async () => {
  let inspection: Record<string, unknown> | undefined;
  const waiting: ReceivingLine = {
    ...line,
    status: "Ожидание",
    shipping_document_url: "https://files.test/upd.pdf",
    quality_document_url: "https://files.test/quality.pdf",
    nonconformities: ["Механическое повреждение / брак"],
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [waiting], next_cursor: null });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line: waiting });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  expect(await screen.findByLabelText("Документ УПД/М-15")).toHaveValue(
    "https://files.test/upd.pdf",
  );
  expect(screen.getByLabelText("Документ качества")).toHaveValue(
    "https://files.test/quality.pdf",
  );
  expect(screen.getByLabelText("Механическое повреждение / брак")).toBeChecked();
  expect(screen.getByText("Механическое повреждение / брак: кол-во не указано")).toBeInTheDocument();
  const count = screen.getByLabelText("Кол-во брака, шт");
  expect(count).toHaveValue(null); // a brak line from before the count: typed by the technologist, not assumed
  expect(count).toBeRequired();
  fireEvent.change(count, { target: { value: "3" } });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /^(Принять \d|Провести контроль)/ }));

  await waitFor(() => expect(inspection).toEqual(expect.objectContaining({
    shipping_document_url: "https://files.test/upd.pdf",
    quality_document_url: "https://files.test/quality.pdf",
    manual_nonconformities: ["Механическое повреждение / брак"],
    defect_quantity: "3",
  })));
});

it("ticking брак asks for the defect count, prefilled with the whole fact and capped by it; unticking drops it", async () => {
  const inspections: Record<string, unknown>[] = [];
  let current = line;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [current] });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspections.push(JSON.parse(String(init.body)));
      current = { ...line, status: "Ожидание", nonconformities: ["Механическое повреждение / брак"], defect_quantity: "4", fact_quantity: "8", version: 3 };
      return json({ line: current });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  fireEvent.change(await screen.findByLabelText("Факт, шт"), { target: { value: "8" } });
  expect(screen.queryByLabelText("Кол-во брака, шт")).toBeNull();
  fireEvent.click(screen.getByLabelText("Механическое повреждение / брак"));
  const count = screen.getByLabelText("Кол-во брака, шт");
  expect(count).toHaveValue(8);
  expect(count).toHaveAttribute("max", "8");
  fireEvent.change(count, { target: { value: "4" } });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /^(Принять \d|Провести контроль)/ }));
  await waitFor(() => expect(inspections).toHaveLength(1));
  expect(inspections[0]).toMatchObject({ manual_nonconformities: ["Механическое повреждение / брак"], defect_quantity: "4" });
  expect(await screen.findByText("Механическое повреждение / брак: 4 шт")).toBeInTheDocument();
});

it("a line without брак sends no defect count", async () => {
  let inspection: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [line] });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReceivingPage />);
  await openRow();
  fireEvent.click(await screen.findByLabelText("Механическое повреждение / брак"));
  fireEvent.click(screen.getByLabelText("Механическое повреждение / брак")); // unticked again
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /^(Принять \d|Провести контроль)/ }));
  await waitFor(() => expect(inspection).toBeDefined());
  expect(inspection).not.toHaveProperty("defect_quantity");
});

it("batches with брак take a defect count per batch", async () => {
  let inspection: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [line] });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line, lines: [line] });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReceivingPage />);
  await openRow();
  fireEvent.click(await screen.findByRole("button", { name: "+ партия" }));
  fireEvent.change(screen.getByLabelText("Партия 1: факт"), { target: { value: "6" } });
  fireEvent.change(screen.getByLabelText("Партия 2: факт"), { target: { value: "4" } });
  fireEvent.click(screen.getByLabelText("Механическое повреждение / брак"));
  expect(screen.queryByLabelText("Кол-во брака, шт")).toBeNull(); // the per-batch column instead
  expect(screen.getByLabelText("Партия 1: кол-во брака")).toHaveValue(6);
  fireEvent.change(screen.getByLabelText("Партия 1: кол-во брака"), { target: { value: "1" } });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /2 партии · 10 шт$/ }));
  await waitFor(() => expect(inspection).toBeDefined());
  expect(inspection).not.toHaveProperty("defect_quantity");
  expect(inspection!.batches).toEqual([
    expect.objectContaining({ fact_quantity: "6", defect_quantity: "1" }),
    expect.objectContaining({ fact_quantity: "4", defect_quantity: "4" }),
  ]);
});

it("shows that a paid shortfall went back to procurement as a backorder", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (isQueue(String(input))) {
      return json({ lines: [{ ...line, status: "Ожидание", backorder_quantity: "2.5", nonconformities: ["Недовоз (УПД < заказ)"] }] });
    }
    throw new Error(`Unexpected request: ${String(input)}`);
  });

  render(<ReceivingPage />);
  await openRow();

  expect(await screen.findByText("Недовоз 2.5 шт — оплаченный остаток ушёл в закупку дозавозом")).toBeInTheDocument();
});

it("opens a new incoming-control revision only for a line with a held act", async () => {
  const inspected: ReceivingLine = { ...line, status: "Ожидание", verdict: "Условно годен", version: 3 };
  let revision: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: revision ? [{ ...inspected, status: "Архив ВК", version: 4 }] : [inspected, { ...line, id: "other", legacy_id: "SM-20260921-02" }] });
    if (path.endsWith("/vk-revision") && init?.method === "POST") {
      revision = JSON.parse(String(init.body));
      return json({ archived: { ...inspected, status: "Архив ВК" }, line });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow("SM-20260921-02");
  expect(screen.queryByRole("button", { name: "Провести новый ВК" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  await openRow("SM-20260921-01");
  const buttons = await screen.findAllByRole("button", { name: "Провести новый ВК" });
  expect(buttons).toHaveLength(1);
  fireEvent.click(buttons[0]);
  // Вопрос — окном ERP; «Отмена» ничего не пишет.
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Провести новый контроль SM-20260921-01?" })).getByRole("button", { name: "Отмена" }));
  expect(revision).toBeUndefined();
  fireEvent.click(buttons[0]);
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Провести новый контроль SM-20260921-01?" })).getByRole("button", { name: "Провести новый ВК" }));

  await waitFor(() => expect(revision).toEqual({ version: 3 }));
  expect(await screen.findByText(/Архив ВК: акты этой строки/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Провести новый ВК" })).toBeNull();
});

it("a row click opens the ВК as a window; Esc closes it, typed data asks before closing", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (isQueue(String(input))) return json({ lines: [line], next_cursor: null });
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  render(<ReceivingPage />);
  await openRow();
  const dialog = await screen.findByRole("dialog", { name: "Входной контроль SM-20260921-01" });
  expect(within(dialog).getByRole("button", { name: "Принять 10 шт" })).toBeInTheDocument();
  expect(document.querySelector("tr.detail")).toBeNull(); // no inline row under the queue any more

  // A miss beside a form window keeps it — the typed data would be lost.
  fireEvent.mouseDown(dialog.parentElement!);
  expect(screen.getByRole("dialog", { name: "Входной контроль SM-20260921-01" })).toBe(dialog);

  fireEvent.keyDown(dialog, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();

  await openRow();
  const again = await screen.findByRole("dialog", { name: "Входной контроль SM-20260921-01" });
  fireEvent.change(within(again).getByLabelText("Партия поставщика"), { target: { value: "LOT-1" } });
  fireEvent.keyDown(again, { key: "Escape" });
  const ask = screen.getByRole("dialog", { name: "Закрыть без сохранения?" });
  fireEvent.click(within(ask).getByRole("button", { name: "Остаться" }));
  expect(screen.queryByRole("dialog", { name: "Закрыть без сохранения?" })).toBeNull();
  expect(within(again).getByLabelText("Партия поставщика")).toHaveValue("LOT-1");

  // «Отмена» и × спрашивают так же.
  fireEvent.click(within(again).getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Остаться" }));
  fireEvent.click(within(again).getByRole("button", { name: "Закрыть окно" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Закрыть без сохранения" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("the ВК window shows the server error inside it and closes freely once the ВК went through", async () => {
  let fail = true;
  let current = line;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [current], next_cursor: null });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      if (fail) return new Response(JSON.stringify({ detail: "Строка изменена другим пользователем" }), { status: 409, headers: { "Content-Type": "application/json" } });
      current = { ...line, status: "Принято", verdict: "Годен", grn: "PPM.26.0000009", version: 3 };
      return json({ line: current });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReceivingPage />);
  await openRow();
  const dialog = await screen.findByRole("dialog", { name: "Входной контроль SM-20260921-01" });
  fireEvent.change(within(dialog).getByLabelText("Партия поставщика"), { target: { value: "LOT-1" } });
  chooseCategories();
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 10 шт" }));
  expect(await within(dialog).findByText("Строка изменена другим пользователем")).toBeInTheDocument();
  expect(within(dialog).getByLabelText("Партия поставщика")).toHaveValue("LOT-1"); // kept for a retry

  fail = false;
  chooseCategories();
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 10 шт" }));
  const done = await screen.findByRole("dialog", { name: "Строка приёмки SM-20260921-01" });
  expect(await within(done).findByText("Присвоены ГРН: SM-20260921-01 — PPM.26.0000009")).toBeInTheDocument();
  expect(within(done).getByRole("button", { name: "Передать на склад" })).toBeInTheDocument();
  fireEvent.keyDown(done, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText("Присвоены ГРН: SM-20260921-01 — PPM.26.0000009")).toBeInTheDocument(); // the result stays on the page
});

it("after the ВК went through, Esc pressed the moment the card appears closes the window without asking", async () => {
  let current = line;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [current], next_cursor: null });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      current = { ...line, status: "Принято", verdict: "Годен", grn: "PPM.26.0000009", version: 3 };
      return json({ line: current });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReceivingPage />);
  await openRow();
  const dialog = await screen.findByRole("dialog", { name: "Входной контроль SM-20260921-01" });
  fireEvent.change(within(dialog).getByLabelText("Партия поставщика"), { target: { value: "LOT-1" } });
  chooseCategories();
  // Без findBy*: его хвостовой setTimeout(0) даёт эффектам React отработать — гонку ловит только Esc сразу после отрисовки.
  const environment = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
  const before = environment.IS_REACT_ACT_ENVIRONMENT;
  environment.IS_REACT_ACT_ENVIRONMENT = false;
  try {
    const escaped = new Promise<void>((resolve) => {
      const observer = new MutationObserver(() => {
        const done = screen.queryByRole("dialog", { name: "Строка приёмки SM-20260921-01" });
        if (!done) return;
        observer.disconnect();
        fireEvent.keyDown(done, { key: "Escape" });
        resolve();
      });
      observer.observe(document.body, { childList: true, subtree: true, attributes: true });
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Принять 10 шт" }));
    await escaped;
  } finally { environment.IS_REACT_ACT_ENVIRONMENT = before; }
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("ID-6: a view-only user opens the line as a read-only window that a click beside closes", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (isQueue(String(input))) return json({ lines: [{ ...line, nonconformities: ["Механическое повреждение / брак"], defect_quantity: "2" }], next_cursor: null });
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  render(<ReceivingPage readOnly />);
  await openRow();
  const dialog = await screen.findByRole("dialog", { name: "Строка приёмки SM-20260921-01" });
  expect(within(dialog).getByText("Механическое повреждение / брак: 2 шт")).toBeInTheDocument();
  expect(within(dialog).queryByRole("textbox")).toBeNull();
  expect(within(dialog).queryByRole("button", { name: /^(Принять \d|Провести контроль)/ })).toBeNull();
  fireEvent.mouseDown(dialog.parentElement!);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("ID-6: view mode shows the queue without inspection, placement or a new ВК", async () => {
  const accepted = { ...line, id: "20000000-0000-0000-0000-000000000002", legacy_id: "SM-20260921-02", status: "Принято", verdict: "Годен", grn: "FRX.26.0000002" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [line, accepted], next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage readOnly />);

  expect(await screen.findByText(/SM-20260921-01/)).toBeInTheDocument();
  expect(screen.getByText(/SM-20260921-02/)).toBeInTheDocument();
  expect(screen.getByText("Приёмка открыта вам только на просмотр.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^(Принять \d|Провести контроль)/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Передать на склад" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Провести новый ВК" })).not.toBeInTheDocument();
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
});

it("returns an accepted line to the supplier with a shared reason and the chosen quantity", async () => {
  const accepted = {
    ...line,
    status: "Принято",
    version: 5,
    grn: "FRX.26.0000001",
    fact_quantity: "10",
    accepted_quantity: "10",
    warehouse_event_emitted: true,
    storage_location: "1F4",
    stock_warehouse: "ЦАР",
    stock_balance: "10",
  };
  let sent: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [accepted] });
    if (path === "/api/receiving/supplier-return" && init?.method === "POST") {
      sent = JSON.parse(String(init.body));
      return json({ lines: [{ ...accepted, status: "Возврат" }], writeoffs: 1, notes: [], message: "Возврат оформлен (1): Разъём (FRX.26.0000001). Статус приёмки → «Возврат»; списаний со склада: 1." });
    }
    if (path === "/api/receiving/supplier-return") {
      return json({
        lines: [accepted],
        reasons: ["Механическое повреждение / брак", "Отказ от поставки (иное)"],
        modes: { wait: "Ждём замену — строка снова «В пути»", close: "Заказ закрыт — «Возврат»" },
      });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Возврат поставщику" }));
  fireEvent.click(await screen.findByLabelText("Вернуть: Разъём, SM-20260921-01"));
  const count = screen.getByLabelText("Количество: Разъём, SM-20260921-01");
  expect(count).toHaveValue(10); // вся позиция — видимым числом
  fireEvent.change(count, { target: { value: "4" } });
  expect(screen.getByText("4 шт")).toBeInTheDocument(); // спишется со склада
  fireEvent.change(screen.getByLabelText("Причина"), { target: { value: "Механическое повреждение / брак" } });
  fireEvent.change(screen.getByLabelText("№ претензии"), { target: { value: "П-17" } });
  fireEvent.click(screen.getByLabelText("Ждём замену — строка снова «В пути»"));
  fireEvent.click(screen.getByRole("button", { name: "Вернуть 1 поз." }));
  expect(sent).toBeUndefined();
  const ask = await screen.findByRole("dialog", { name: "Вернуть поставщику 1 поз.?" });
  expect(ask.textContent).toContain("Со склада спишется 4 шт. Ждём замену");
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуть 1 поз." }));

  await screen.findByText(/Возврат оформлен \(1\)/);
  expect(sent).toEqual({
    items: [{ id: accepted.id, version: 5, quantity: "4" }],
    reason: "Механическое повреждение / брак",
    mode: "wait",
    claim: "П-17",
    comment: "",
  });
});

it("hides the supplier return in view mode", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [line] }));

  render(<ReceivingPage readOnly />);

  await screen.findByText(/SM-20260921-01/);
  expect(screen.queryByRole("button", { name: "Возврат поставщику" })).toBeNull();
});

it("RC-13: splits a delivery into manufacturer batches, each with its own quantity and series", async () => {
  let inspection: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [line] });
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line: { ...line, grn: "FRX.26.0000001" }, lines: [{ ...line, grn: "FRX.26.0000001" }, { ...line, legacy_id: "SM-20260921-01-П2", grn: "FRX.26.0000002" }] });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  fireEvent.change(await screen.findByLabelText("Документ УПД/М-15"), { target: { value: "https://files.test/upd.pdf" } });
  fireEvent.change(screen.getByLabelText("№ УПД/М-15"), { target: { value: "УПД-512" } });
  fireEvent.click(screen.getByRole("button", { name: "+ партия" }));
  fireEvent.change(screen.getByLabelText("Партия 1: по УПД"), { target: { value: "6" } });
  fireEvent.change(screen.getByLabelText("Партия 1: партия поставщика"), { target: { value: "A1" } });
  fireEvent.change(screen.getByLabelText("Партия 2: по УПД"), { target: { value: "4" } });
  fireEvent.change(screen.getByLabelText("Партия 2: партия поставщика"), { target: { value: "B2" } });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /2 партии · 10 шт$/ }));

  await waitFor(() => expect(inspection).toEqual(expect.objectContaining({
    document_number: "УПД-512",
    batches: [
      expect.objectContaining({ document_quantity: "6", series: "A1" }),
      expect.objectContaining({ document_quantity: "4", series: "B2" }),
    ],
  })));
  expect(await screen.findByText(/Присвоены ГРН: SM-20260921-01 — FRX.26.0000001; SM-20260921-01-П2 — FRX.26.0000002/)).toBeInTheDocument();
});

it("RC-8: unpacks an accepted line into packages before placement", async () => {
  const accepted: ReceivingLine = { ...line, status: "Принято", verdict: "Годен", grn: "FRX.26.0000001", fact_quantity: "10", version: 3 };
  let body: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [accepted] });
    if (path.endsWith("/unpack") && init?.method === "POST") {
      body = JSON.parse(String(init.body));
      return json({ lines: [{ ...accepted, package: "1", fact_quantity: "7" }, { ...accepted, legacy_id: "SM-20260921-01-П2", package: "2", fact_quantity: "3" }] });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  fireEvent.click(await screen.findByRole("button", { name: "Разукомплектовать на пакеты" }));
  fireEvent.change(screen.getByLabelText("Пакет 1"), { target: { value: "7" } });
  fireEvent.change(screen.getByLabelText("Пакет 2"), { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "Разукомплектовать (сумма = 10)" }));

  await waitFor(() => expect(body).toEqual({ version: 3, quantities: ["7", "3"] }));
  expect(await screen.findByText(/Разукомплектовано: SM-20260921-01 — пакет 1, 7 шт; SM-20260921-01-П2 — пакет 2, 3 шт/)).toBeInTheDocument();
});

it("filters the queue by status preset and searches by words", async () => {
  const accepted = { ...line, id: "20000000-0000-0000-0000-000000000002", legacy_id: "SM-20260921-02", status: "Принято", name: "Провод МГТФ" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (isQueue(String(input))) return json({ lines: [line, accepted], next_cursor: null });
    throw new Error(`Unexpected request: ${String(input)}`);
  });

  render(<ReceivingPage />);
  await screen.findByText("SM-20260921-02");
  fireEvent.change(screen.getByLabelText("Поиск: Очередь приёмки"), { target: { value: "мгтф" } });
  expect(screen.queryByText("SM-20260921-01")).toBeNull();
  expect(screen.getByText("SM-20260921-02")).toBeInTheDocument();
});

it("chips ask the server for preset / status so the filter works beyond the first page", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    paths.push(String(input));
    return json({ lines: [line], next_cursor: null });
  });
  render(<ReceivingPage />);
  await screen.findByText("SM-20260921-01");

  const queueCalls = () => paths.filter((path) => !path.includes("preset=open"));
  fireEvent.click(screen.getByRole("button", { name: "Принято, не разложено" }));
  await waitFor(() => expect(queueCalls()).toContain("/api/receiving?preset=to_stock"));
  fireEvent.click(screen.getByRole("button", { name: "Архив ВК" }));
  await waitFor(() => expect(queueCalls()).toContain("/api/receiving?preset=archive"));
  fireEvent.click(screen.getByRole("button", { name: "Возврат" }));
  await waitFor(() => expect(queueCalls()).toContain(`/api/receiving?status=${encodeURIComponent("Возврат")}`));
  fireEvent.click(screen.getByRole("button", { name: "На складе" }));
  await waitFor(() => expect(queueCalls()).toContain("/api/receiving?preset=done"));
});

it("hides ID and Назначение by default but keeps them in the column picker", async () => {
  localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [line], next_cursor: null }));
  render(<ReceivingPage />);
  await screen.findByText("CON-001 · Разъём");
  expect(screen.queryByRole("columnheader", { name: /^ID/ })).toBeNull();
  expect(screen.queryByRole("columnheader", { name: /^Назначение/ })).toBeNull();
  expect(screen.queryByText("SM-20260921-01")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  expect(screen.getByLabelText("ID")).toBeTruthy();
  expect(screen.getByLabelText("Назначение")).toBeTruthy();
});

const deliveryLines: ReceivingLine[] = [
  { ...line, id: "30000000-0000-0000-0000-000000000001", legacy_id: "SM-1", article: "A-1", name: "Разъём", supplier: "ООО «Элитан Трейд»", order_number: "PO-004", expected_arrival: "2026-10-06", version: 3 },
  { ...line, id: "30000000-0000-0000-0000-000000000002", legacy_id: "SM-2", article: "A-2", name: "Клемма", supplier: "ООО «Элитан Трейд»", order_number: "PO-001", expected_arrival: "2026-10-06", version: 5, status: "Ожидание" },
  { ...line, id: "30000000-0000-0000-0000-000000000003", legacy_id: "SM-3", article: "A-3", name: "Провод", supplier: "ИП Иванов", order_number: "PO-009", expected_arrival: "2026-10-08" },
];

function mockDelivery(respond: (body: Record<string, unknown>) => Response | Promise<Response>) {
  const calls: Record<string, unknown>[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: deliveryLines, next_cursor: null });
    if (path === "/api/receiving/deliveries" && init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      calls.push(body);
      return respond(body);
    }
    if (path.startsWith("/api/warehouse")) return json({});
    throw new Error(`unexpected ${path}`);
  });
  return calls;
}

const accepted = (lines: ReceivingLine[]) => json({
  delivery_id: "d1",
  lines: lines.map((item, index) => ({ ...item, status: "Принято", grn: `CSM-0${index + 1}`, version: item.version + 1 })),
});

it("Пр-2: the open queues carry their counts on the chips, the status column is a status chip", async () => {
  const quarantine = { ...line, id: "20000000-0000-0000-0000-000000000003", legacy_id: "SM-20260921-03", status: "Карантин" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [line, quarantine], next_cursor: null }));
  render(<ReceivingPage />);
  await screen.findByText("SM-20260921-03");
  expect(await screen.findByRole("button", { name: "В пути · 1" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Карантин · 1" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Ожидание · 0" })).toBeInTheDocument();
  expect(document.querySelector(".status-chip[data-tone=\"warning\"]")).not.toBeNull();
  expect(document.querySelector("td .status")).toBeNull();
});

it("groups «Ожидаются» by supplier with orders, positions and the expected date", async () => {
  mockDelivery(() => accepted([]));
  render(<ReceivingPage />);
  const block = await screen.findByRole("region", { name: "Ожидаются" });
  const text = block.textContent ?? "";
  expect(text).toContain("ООО «Элитан Трейд» · 2 поз. · PO-001, PO-004ждём 06.10.2026");
  expect(text).toContain("ИП Иванов · 1 поз. · PO-009ждём 08.10.2026");
  expect(text.indexOf("Элитан")).toBeLessThan(text.indexOf("Иванов"));
});

it("an untouched delivery shows and sends the ordered quantities as numbers, and says so before «Принять»", async () => {
  const calls = mockDelivery((body) => accepted(deliveryLines.slice(0, (body.lines as unknown[]).length)));
  render(<ReceivingPage />);
  await screen.findByRole("region", { name: "Ожидаются" });
  fireEvent.click(screen.getAllByRole("button", { name: "Принять поставку" })[0]);
  fireEvent.change(await screen.findByLabelText("УПД №"), { target: { value: "УПД-5" } });
  fireEvent.change(screen.getByLabelText("Дата УПД"), { target: { value: "2026-10-05" } });
  fireEvent.change(screen.getByLabelText("Место для всех"), { target: { value: "1F4" } });
  // Пустого поля, которое молча значит «как заказано», нет: число видно и помечено.
  expect(screen.getByLabelText("По УПД: A-1 · Разъём")).toHaveValue(10);
  expect(screen.getByLabelText("Факт: A-1 · Разъём")).toHaveValue(10);
  expect(screen.getAllByText("как в заказе")).toHaveLength(2);
  expect(document.querySelector(".rcv-foot-note")).toHaveTextContent("не задана категория у 2 · факт как в заказе у 2");
  expect(screen.getAllByRole("option", { name: "— задайте выше или здесь" })).toHaveLength(2);
  chooseCategories();
  expect(document.querySelector(".rcv-foot-note")).toHaveTextContent(/^факт как в заказе у 2$/);
  expect(screen.getAllByRole("option", { name: "PPM · как для всех" })).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));

  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]).toEqual({
    lines: [
      {grn_category:"PPM",grn_context:{},expiry_required:false, id: deliveryLines[0].id, version: 3, document_quantity: "10", fact_quantity: "10", storage_location: "1F4" },
      {grn_category:"PPM",grn_context:{},expiry_required:false, id: deliveryLines[1].id, version: 5, document_quantity: "10", fact_quantity: "10", storage_location: "1F4" },
    ],
    shipping_document_url: null,
    document_number: "УПД-5",
    document_date: "2026-10-05",
    warehouse: "ЦАР",
  });
  expect(await screen.findByText("Принято 2 позиции, ГРН присвоены")).toBeTruthy();
  expect(screen.getByText("CSM-01")).toBeTruthy();
});

it("the УПД is optional: a delivery goes without number and date and the banner keeps the ЭДО note", async () => {
  const calls = mockDelivery(() => json({
    delivery_id: "d1",
    lines: [deliveryLines[0], deliveryLines[1]].map((item, index) => ({
      ...item, status: "Принято", grn: `CSM-0${index + 1}`, version: item.version + 1, shipping_document_note: "УПД не приложен — придёт по ЭДО",
    })),
  }));
  render(<ReceivingPage />);
  await screen.findByRole("region", { name: "Ожидаются" });
  fireEvent.click(screen.getAllByRole("button", { name: "Принять поставку" })[0]);
  expect(await screen.findByLabelText("УПД №")).toHaveAttribute("placeholder", "можно позже, по ЭДО");
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]).toMatchObject({ document_number: "", document_date: null, shipping_document_url: null });
  expect(await screen.findByText("Принято 2 позиции, ГРН присвоены; УПД не приложен — придёт по ЭДО (внесите кнопкой «Внести УПД»)")).toBeTruthy();
});

it("a discrepancy row sends the fact, an unticked line stays out, the deviation select sends the deviation", async () => {
  const calls = mockDelivery(() => accepted([deliveryLines[0]]));
  render(<ReceivingPage />);
  await screen.findByRole("region", { name: "Ожидаются" });
  fireEvent.click(screen.getAllByRole("button", { name: "Принять поставку" })[0]);
  fireEvent.click(await screen.findByLabelText("Пришло: A-2 · Клемма"));
  fireEvent.change(screen.getByLabelText("Факт: A-1 · Разъём"), { target: { value: "8" } });
  fireEvent.change(screen.getByLabelText("Отклонение: A-1 · Разъём"), { target: { value: "brak" } });
  const count = screen.getByLabelText("Кол-во брака, шт: A-1 · Разъём");
  expect(count).toHaveValue(8); // the whole fact by default, capped by it
  expect(count).toHaveAttribute("max", "8");
  expect(count).toBeRequired();
  fireEvent.change(count, { target: { value: "2" } });
  expect(screen.getByText("недостача −2 шт")).toHaveClass("rcv-bad"); // факт против УПД — красным
  expect(screen.getByText("не пришло")).toBeInTheDocument();
  expect(document.querySelector(".rcv-foot-note")).toHaveTextContent("недостача у 1 · брак у 1");
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять 1 поз." }));

  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0].lines).toEqual([
    {grn_category:"PPM",grn_context:{},expiry_required:false, id: deliveryLines[0].id, version: 3, document_quantity: "10", fact_quantity: "8", deviation: "brak", deviation_quantity: "2" },
  ]);
});

it("names the shortfall backorder in the success banner", async () => {
  mockDelivery(() => json({
    delivery_id: "d1",
    lines: [{ ...deliveryLines[0], status: "Принято", grn: "CSM-01", backorder_quantity: "4" }],
  }));
  render(<ReceivingPage />);
  await screen.findByRole("region", { name: "Ожидаются" });
  fireEvent.click(screen.getAllByRole("button", { name: "Принять поставку" })[0]);
  chooseCategories();
  fireEvent.click(await screen.findByRole("button", { name: "Принять 2 поз." }));
  expect(await screen.findByText("Принято 1 позиция, ГРН присвоены; недовоз → дозавоз: A-1 · Разъём 4 шт")).toBeTruthy();
});

it("409 asks to refresh the list; another error shows the server text", async () => {
  let status = 409;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: deliveryLines, next_cursor: null });
    if (path === "/api/receiving/deliveries" && init?.method === "POST") {
      return new Response(JSON.stringify({ detail: status === 409 ? "Конкурентное изменение" : "В одной поставке позиции разных складов" }), { status, headers: { "Content-Type": "application/json" } });
    }
    return json({});
  });
  render(<ReceivingPage />);
  await screen.findByRole("region", { name: "Ожидаются" });
  fireEvent.click(screen.getAllByRole("button", { name: "Принять поставку" })[0]);
  chooseCategories();
  fireEvent.click(await screen.findByRole("button", { name: "Принять 2 поз." }));
  expect(await screen.findByText("Строки изменились — обновите список")).toBeTruthy();
  status = 422;
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
  expect(await screen.findByText("В одной поставке позиции разных складов")).toBeTruthy();
});

it("RC-9: prints an issued act from the line card", async () => {
  const accepted: ReceivingLine = { ...line, status: "Принято", verdict: "Годен", grn: "FRX.26.0000001", acts: [{ kind: "incoming", title: "Акт входного контроля", number: "ВК-20260921-01", date: "2026-09-21" }] };
  const requested: string[] = [];
  vi.spyOn(window, "open").mockReturnValue(null);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [accepted] });
    if (path.includes("/acts/")) {
      requested.push(path);
      return json({ sheet: { title: "АКТ", subtitle: "", columns: [], rows: [], sign: "", note: "" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  await openRow();
  fireEvent.click(await screen.findByRole("button", { name: "Акт входного контроля № ВК-20260921-01" }));
  await waitFor(() => expect(requested).toEqual([`/api/receiving/${line.id}/acts/incoming`]));
});

it("stores the УПД scan in ERP and puts its link into the inspection", async () => {
  let upload: Record<string, unknown> | undefined;
  let inspection: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: [{ ...line, article: "Разъём", grn_prefix: "FRX" }] });
    if (path === "/api/receiving/files" && init?.method === "POST") {
      upload = JSON.parse(String(init.body));
      return json({ url: "/api/receiving/files/30000000-0000-0000-0000-000000000001", file_name: "УПД SM-20260921-01.pdf", size: 3 });
    }
    if (path.endsWith("/inspect") && init?.method === "POST") {
      inspection = JSON.parse(String(init.body));
      return json({ line });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReceivingPage />);
  expect(await screen.findByText("Разъём")).toBeInTheDocument(); // артикул = наименование — один раз
  await openRow();
  expect(screen.getByLabelText("Категория ГРН",{exact:true})).toHaveValue("");
  const scan = new File(["pdf"], "скан.pdf", { type: "application/pdf" });
  fireEvent.change(screen.getByLabelText("Файл: Документ УПД/М-15"), { target: { files: [scan] } });

  await waitFor(() => expect(screen.getByLabelText("Документ УПД/М-15")).toHaveValue("/api/receiving/files/30000000-0000-0000-0000-000000000001"));
  expect(upload).toEqual(expect.objectContaining({ line_id: line.id, kind: "upd", file_name: "скан.pdf", content_type: "application/pdf" }));
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: /^(Принять \d|Провести контроль)/ }));
  await waitFor(() => expect(inspection).toEqual(expect.objectContaining({
    shipping_document_url: "/api/receiving/files/30000000-0000-0000-0000-000000000001",
  })));
});

it("requires an explicit category even when a line has an old inferred prefix", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (isQueue(String(input))) return json({ lines: [{ ...line, grn_prefix: null }] });
    throw new Error(`Unexpected request: ${String(input)}`);
  });

  render(<ReceivingPage />);
  await openRow();
  const prefix = await screen.findByLabelText("Категория ГРН",{exact:true});
  expect(prefix).toBeRequired();
  expect(prefix).toHaveValue("");
});


const orderLines: ReceivingLine[] = [1, 2, 3].map((n) => ({
  ...line,
  id: `20000000-0000-0000-0000-00000000010${n}`,
  legacy_id: `SM-20260921-0${n}`,
  order_number: "PO-001",
  version: n,
}));

it("groups by order by default and applies one УПД to the ticked rows of a group only", async () => {
  let sent: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (isQueue(path)) return json({ lines: orderLines, next_cursor: null });
    if (path === "/api/receiving/documents" && init?.method === "POST") {
      sent = JSON.parse(String(init.body));
      return json({ lines: [] });
    }
    throw new Error(`unexpected ${path}`);
  });
  render(<ReceivingPage />);

  const header = await screen.findByText(`Заказ PO-001 · ${line.supplier}`, { selector: "strong" });
  expect(header.parentElement?.textContent).toBe(`Заказ PO-001 · ${line.supplier} · 3`);
  fireEvent.click(screen.getByLabelText("Выбрать группу"));
  fireEvent.click(screen.getByLabelText("Выбрать: CON-001 · Разъём, SM-20260921-02"));
  expect(header.parentElement?.textContent).toBe(`Заказ PO-001 · ${line.supplier} · 3 · выбрано 2`);
  fireEvent.click(screen.getByRole("button", { name: "Внести УПД" }));

  expect(await screen.findByText("УПД для 2 позиций")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("№ УПД/М-15"), { target: { value: "УПД-7" } });
  fireEvent.change(screen.getByLabelText("Дата УПД/М-15"), { target: { value: "2026-09-20" } });
  fireEvent.click(screen.getByRole("button", { name: "Внести УПД в 2 позиции" }));

  await waitFor(() => expect(sent).toBeTruthy());
  expect(sent).toEqual({
    lines: [
      { id: orderLines[0].id, version: 1 },
      { id: orderLines[2].id, version: 3 },
    ],
    shipping_document_url: null,
    document_number: "УПД-7",
    document_date: "2026-09-20",
  });
  expect(await screen.findByText("УПД № УПД-7 от 20.09.2026 внесён: 2 позиции")).toBeTruthy();
});

it("enables «Внести УПД» for accepted rows, also on stock — УПД по ЭДО comes after acceptance", async () => {
  const accepted = { ...orderLines[1], status: "Принято" };
  const onStock = { ...orderLines[2], status: "Принято", warehouse_event_emitted: true };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [orderLines[0], accepted, onStock], next_cursor: null }));
  render(<ReceivingPage />);

  await screen.findByText(/^Заказ PO-001/, { selector: "strong" });
  fireEvent.click(screen.getByLabelText("Выбрать группу"));

  expect((screen.getByRole("button", { name: "Внести УПД" }) as HTMLButtonElement).disabled).toBe(false);
});

it("disables «Внести УПД» when an archived ВК row is selected", async () => {
  const archived = { ...orderLines[1], status: "Архив ВК" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [orderLines[0], archived], next_cursor: null }));
  render(<ReceivingPage />);

  await screen.findByText(/^Заказ PO-001/, { selector: "strong" });
  fireEvent.click(screen.getByLabelText("Выбрать группу"));

  expect((screen.getByRole("button", { name: "Внести УПД" }) as HTMLButtonElement).disabled).toBe(true);
});

it("hides «Скопировать ГРН» when no selected row has a ГРН", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [orderLines[0], { ...orderLines[1], grn: "ГРН-1" }], next_cursor: null }));
  render(<ReceivingPage />);
  await screen.findByText(/^Заказ PO-001/, { selector: "strong" });
  fireEvent.click(screen.getByLabelText("Выбрать: CON-001 · Разъём, SM-20260921-01"));
  expect(screen.queryByRole("button", { name: "Скопировать ГРН" })).toBeNull();
  fireEvent.click(screen.getByLabelText("Выбрать: CON-001 · Разъём, SM-20260921-02"));
  expect(screen.getByRole("button", { name: "Скопировать ГРН" })).toBeTruthy();
});

it("shows the УПД column as dd.mm.yyyy", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [{ ...orderLines[0], document_number: "771", document_date: "2026-10-04" }], next_cursor: null }));
  render(<ReceivingPage />);
  expect(await screen.findByText("771 от 04.10.2026")).toBeTruthy();
});

it("names the document in the success banner", async () => {
  const { updDoneText } = await import("./ReceivingPage");
  expect(updDoneText({ url: "", number: "771", date: "2026-10-04" }, 6)).toBe("УПД № 771 от 04.10.2026 внесён: 6 позиций");
  expect(updDoneText({ url: "", number: "771", date: "" }, 1)).toBe("УПД № 771 внесён: 1 позиция");
  expect(updDoneText({ url: "", number: "", date: "2026-10-04" }, 3)).toBe("УПД от 04.10.2026 внесён: 3 позиции");
  expect(updDoneText({ url: "/f.pdf", number: " ", date: "" }, 5)).toBe("Файл УПД внесён: 5 позиций");
});

it("shows the nomenclature item under the line name", async () => {
  const calls: string[] = [];
  const serve = () => vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    calls.push(path);
    if (isQueue(path)) return json({ lines: [line], next_cursor: null, total: 1 });
    if (path.startsWith("/api/purchasing/items/for-receiving")) {
      return json({ [line.id]: { item_id: "i1", name: "Разъём SMA (номенклатура)", category: "connector", via: "chain" } });
    }
    return json({});
  });
  serve();
  render(<ReceivingPage />);
  expect(await screen.findByText("Разъём SMA (номенклатура)")).toBeInTheDocument();
  expect(calls).toContain(`/api/purchasing/items/for-receiving?ids=${line.id}`);
});

function chooseCategories() {
  const common = screen.queryByLabelText("Категория для всех") as HTMLSelectElement | null;
  if (common && !common.value) fireEvent.change(common, { target: { value: "PPM" } });
  screen.queryAllByLabelText("Категория ГРН",{exact:true}).forEach(select=>{if(!(select as HTMLSelectElement).value)fireEvent.change(select,{target:{value:"PPM"}});});
}

// --- введённое не теряется, пустое не значит число молча, ссылка на строку -------------------------------------

async function openDelivery() {
  render(<ReceivingPage />);
  await screen.findByRole("region", { name: "Ожидаются" });
  fireEvent.click(screen.getAllByRole("button", { name: "Принять поставку" })[0]);
  return screen.findByRole("dialog", { name: "Поставка: ООО «Элитан Трейд»" });
}

it("R1: Esc over a delivery with typed quantities asks first and «Остаться» keeps them; an untouched one closes at once", async () => {
  mockDelivery(() => accepted([]));
  const untouched = await openDelivery();
  fireEvent.keyDown(untouched, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();

  fireEvent.click(screen.getAllByRole("button", { name: "Принять поставку" })[0]);
  const dialog = await screen.findByRole("dialog", { name: "Поставка: ООО «Элитан Трейд»" });
  fireEvent.change(screen.getByLabelText("Факт: A-1 · Разъём"), { target: { value: "7" } });
  fireEvent.keyDown(dialog, { key: "Escape" });
  fireEvent.click(within(screen.getByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Остаться" }));
  expect(screen.getByLabelText("Факт: A-1 · Разъём")).toHaveValue(7);
  fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Закрыть без сохранения" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("R1: an accepted delivery closes without a question", async () => {
  mockDelivery(() => accepted(deliveryLines.slice(0, 2)));
  const dialog = await openDelivery();
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
  await within(dialog).findByText("CSM-01");
  expect(within(dialog).queryByLabelText("УПД №")).toBeNull(); // проведённую поставку здесь больше не правят
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть окно" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

/** Нажатие мышью по-настоящему: фокус уходит из поля (blur) раньше щелчка по кнопке. */
function press(button: HTMLElement) {
  const field = document.activeElement as HTMLElement | null;
  button.focus();
  if (document.activeElement !== button) field?.blur(); // отключённая кнопка фокус не берёт, но поле его теряет
  fireEvent.click(button);
}
function erase(field: HTMLElement, value = "") {
  field.focus();
  fireEvent.change(field, { target: { value } });
}

it("R3: an erased or wrong «Факт» never turns back into the prefill: leaving the field and pressing «Принять» books nothing", async () => {
  const calls = mockDelivery(() => accepted(deliveryLines.slice(0, 2)));
  await openDelivery();
  chooseCategories();
  const fact = screen.getByLabelText("Факт: A-1 · Разъём");
  for (const value of ["", "8,,5", "0"]) {
    erase(fact, value);
    expect(fact).toHaveFocus();
    press(screen.getByRole("button", { name: "Принять 2 поз." }));
    expect(fact).not.toHaveFocus();
    expect(fact).toHaveValue(value === "0" ? 0 : null); // подставленные 10 не вернулись
    expect(fact).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(value === "0" ? "не пришло — снимите галочку у строки" : "укажите количество")).toHaveClass("rcv-bad");
    expect(fact).toHaveAttribute("title", value === "0" ? "не пришло — снимите галочку у строки" : "Укажите количество больше нуля");
    expect(screen.getByRole("button", { name: "Принять 2 поз." })).toBeDisabled();
    expect(document.querySelector(".rcv-foot-note")).toHaveTextContent("не указано количество у 1 · факт как в заказе у 1");
    fireEvent.submit(document.querySelector("form.rcv-win")!); // Enter мимо кнопки
    expect(calls).toHaveLength(0);
  }

  // Снятая позиция ничего не держит; число снова — и поставка проводится с ним.
  fireEvent.click(screen.getByLabelText("Пришло: A-1 · Разъём"));
  expect(screen.getByRole("button", { name: "Принять 1 поз." })).toBeEnabled();
  fireEvent.click(screen.getByLabelText("Пришло: A-1 · Разъём"));
  erase(screen.getByLabelText("Факт: A-1 · Разъём"), "9");
  press(screen.getByRole("button", { name: "Принять 2 поз." }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect((calls[0].lines as Record<string, unknown>[])[0]).toMatchObject({ document_quantity: "10", fact_quantity: "9" });
});

it("R3: the untouched fact follows «По УПД»; an erased «По УПД» blocks too", async () => {
  const calls = mockDelivery(() => accepted(deliveryLines.slice(0, 2)));
  await openDelivery();
  chooseCategories();
  const fact = screen.getByLabelText("Факт: A-1 · Разъём");
  const document_ = screen.getByLabelText("По УПД: A-1 · Разъём");
  erase(document_);
  press(screen.getByRole("button", { name: "Принять 2 поз." }));
  expect(calls).toHaveLength(0);
  expect(document_).toHaveValue(null);

  erase(document_, "6");
  expect(fact).toHaveValue(6);
  expect(screen.getByText("недовоз −4 шт → дозавоз")).toHaveClass("rcv-warn"); // УПД против заказа — жёлтым
  expect(screen.getByRole("columnheader", { name: "Сверка" }).title).toContain("Жёлтым — УПД против заказа");
  expect(document.querySelector(".rcv-foot-note")).toHaveTextContent("факт как в заказе у 1 · факт как в УПД у 1 · недовоз у 1");
  press(screen.getByRole("button", { name: "Принять 2 поз." }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect((calls[0].lines as Record<string, unknown>[])[0]).toMatchObject({ document_quantity: "6", fact_quantity: "6" });
});

it("R3: входной контроль and its batches book nothing while a quantity is erased", async () => {
  const inspected: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if (String(input).endsWith("/inspect")) { inspected.push(JSON.parse(String(init?.body))); return json({ line }); }
    return json({ lines: [line], next_cursor: null });
  });
  render(<ReceivingPage />);
  await openRow();
  chooseCategories();
  const fact = await screen.findByLabelText("Факт, шт");
  erase(fact);
  const button = screen.getByRole("button", { name: /^Принять \?/ });
  press(button);
  expect(button).toBeDisabled();
  expect(fact).toHaveValue(null);
  expect(document.querySelector(".rcv-foot-note")).toHaveTextContent("не указано количество");
  fireEvent.submit(document.querySelector(".rcv-win form")!);
  erase(fact, "10");

  fireEvent.click(screen.getByRole("button", { name: "+ партия" }));
  chooseCategories();
  expect(screen.getByRole("button", { name: /^Принять 2 партии/ })).toBeDisabled(); // у второй партии числа ещё нет
  erase(screen.getByLabelText("Партия 2: факт"), "4");
  expect(screen.getByRole("button", { name: /^Принять 2 партии/ })).toBeEnabled();
  const first = screen.getByLabelText("Партия 1: факт");
  erase(first);
  press(screen.getByRole("button", { name: /^Принять 2 партии/ }));
  expect(first).toHaveValue(null);
  expect(document.querySelector(".rcv-foot-note")).toHaveTextContent("не указано количество у 1");
  expect(inspected).toHaveLength(0);
});

it("R3: supplier return with an erased quantity is not sent as the whole line", async () => {
  const stocked = { ...line, status: "Принято", version: 5, grn: "PPM.26.0000001", fact_quantity: "10", accepted_quantity: "10", stock_warehouse: "ЦАР", stock_balance: "10" };
  let sent = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if (String(input) === "/api/receiving/supplier-return") {
      if (init?.method === "POST") sent += 1;
      return json({ lines: [stocked], reasons: ["Отказ от поставки (иное)"], modes: { close: "Заказ закрыт — «Возврат»" } });
    }
    return json({ lines: [stocked], next_cursor: null });
  });
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Возврат поставщику" }));
  fireEvent.click(await screen.findByLabelText("Вернуть: Разъём, SM-20260921-01"));
  fireEvent.change(screen.getByLabelText("Причина"), { target: { value: "Отказ от поставки (иное)" } });
  const count = screen.getByLabelText("Количество: Разъём, SM-20260921-01");
  erase(count);
  press(screen.getByRole("button", { name: "Вернуть 1 поз." }));
  expect(count).toHaveValue(null);
  expect(screen.getByRole("button", { name: "Вернуть 1 поз." })).toBeDisabled();
  expect(screen.queryByRole("dialog", { name: "Вернуть поставщику 1 поз.?" })).toBeNull();
  expect(sent).toBe(0);
});

it("supplier return with nothing to return: the text explains, the button is off and names no «0 поз.»", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input) === "/api/receiving/supplier-return"
    ? json({ lines: [], reasons: [], modes: {} }) : json({ lines: [line], next_cursor: null }));
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Возврат поставщику" }));
  expect(await screen.findByText("Принятых позиций нет — возвращать нечего.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Вернуть" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: /0 поз/ })).toBeNull();
});

it("an expired shelf life is not promised as «Принять»: the server returns such a line", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [line], next_cursor: null }));
  render(<ReceivingPage />);
  await openRow();
  fireEvent.change(await screen.findByLabelText("Срок годности"), { target: { value: "2020-01-31" } });
  expect(screen.getByRole("button", { name: "Провести контроль · 10 шт" })).toBeEnabled();
  expect(document.querySelector(".rcv-foot-note")).toHaveTextContent("истёк срок годности — строка уйдёт в «Возврат»");
  // Историческая приёмка сверяет срок с датой УПД.
  fireEvent.click(screen.getByLabelText("Историческая приёмка: срок годности сверяется с датой УПД"));
  fireEvent.change(screen.getByLabelText("Дата УПД/М-15"), { target: { value: "2020-01-10" } });
  expect(screen.getByRole("button", { name: "Принять 10 шт" })).toBeEnabled();
});

it("R2: no category refuses with the count and marks the rows; a row's own category wins over the common one", async () => {
  const calls = mockDelivery(() => accepted(deliveryLines.slice(0, 2)));
  await openDelivery();
  fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
  expect(screen.getByRole("alert")).toHaveTextContent("Не проведено: выберите категорию ГРН у 2 поз. — или одну «Категорию для всех»");
  expect(screen.getByLabelText("Категория ГРН: A-1 · Разъём")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByLabelText("Категория для всех")).toHaveFocus();
  expect(calls).toHaveLength(0);

  chooseCategories();
  fireEvent.change(screen.getByLabelText("Категория ГРН: A-2 · Клемма"), { target: { value: "GOS" } });
  fireEvent.change(within(screen.getByRole("group", { name: "Поля категории: A-2 · Клемма" })).getByLabelText("Назначение / подразделение *"), { target: { value: "Участок пайки" } });
  fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect((calls[0].lines as Record<string, unknown>[]).map((item) => [item.grn_category, item.grn_context])).toEqual([["PPM", {}], ["GOS", { purpose: "Участок пайки" }]]);
});

it("a server refusal names the position, not its ID, and marks its row", async () => {
  mockDelivery(() => new Response(JSON.stringify({ detail: "SM-2: Место «ЯЯ» не найдено" }), { status: 422, headers: { "Content-Type": "application/json" } }));
  await openDelivery();
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
  expect(await screen.findByText("A-2 · Клемма: Место «ЯЯ» не найдено")).toBeInTheDocument();
  expect(screen.getByLabelText("Место: A-2 · Клемма").closest("tr")).toHaveClass("bad");
});

it("входной контроль: untouched quantities are marked, a changed one shows the difference; the fact follows the УПД", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [line], next_cursor: null }));
  render(<ReceivingPage />);
  await openRow();
  const fact = await screen.findByLabelText("Факт, шт");
  expect(fact).toHaveValue(10);
  expect(screen.getAllByText("как в заказе")).toHaveLength(2);
  fireEvent.change(screen.getByLabelText("Количество по УПД, шт"), { target: { value: "8" } });
  expect(fact).toHaveValue(8);
  expect(screen.getByText("как в УПД")).toBeInTheDocument();
  fireEvent.change(fact, { target: { value: "7" } });
  expect(document.querySelector(".rcv-foot-note")).toHaveTextContent("недовоз −2 шт → дозавоз · недостача −1 шт");
  expect(screen.getByRole("button", { name: "Принять 7 шт" })).toBeEnabled();
  fireEvent.click(screen.getByLabelText("Не тот товар (несоответствие счету)"));
  expect(screen.getByRole("button", { name: "Провести контроль · 7 шт" })).toBeEnabled(); // в «Принято» такая строка не попадёт
});

it("R9: a shortage stands inside the verdict, not beside a green «ГОДЕН»", async () => {
  const short = { ...line, status: "Принято", verdict: "Годен", quality_state: "RELEASED", grn: "PPM.26.000003", grn_contract_version: 1, document_quantity: "10", fact_quantity: "8",
    document_number: "УПД-0918", document_date: "2026-12-21", nonconformities: ["Недостача (факт < УПД)", "Отсутствие / несоответствие документа по качеству"],
    acts: [{ kind: "complaint", title: "Акт рекламации", number: "РК-20261222-01", date: "2026-12-22" }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: [short], next_cursor: null }));
  render(<ReceivingPage />);
  expect(await screen.findByText("Годен, недостача 2 шт, без документа качества")).toHaveAttribute("data-tone", "warning");
  expect(screen.queryByText("ГОДЕН ✓")).toBeNull();
  await openRow();
  const dialog = await screen.findByRole("dialog", { name: "Строка приёмки SM-20260921-01" });
  expect(within(dialog).getByText("рекламация № РК-20261222-01")).toBeInTheDocument();
  expect(within(dialog).getByText("УПД-0918 от 21.12.2026")).toBeInTheDocument(); // не «УПД УПД-0918»
});

it("R5: «Ожидаются» shows the four nearest suppliers and the rest on demand", async () => {
  const many = Array.from({ length: 6 }, (_, index) => ({ ...line, id: `m${index}`, legacy_id: `SM-M${index}`, supplier: `Поставщик ${index}`, expected_arrival: `2026-10-1${index}` }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: many, next_cursor: null }));
  render(<ReceivingPage />);
  const block = await screen.findByRole("region", { name: "Ожидаются" });
  expect(within(block).getAllByRole("button", { name: "Принять поставку" })).toHaveLength(4);
  fireEvent.click(within(block).getByRole("button", { name: "Показать ещё 2" }));
  expect(within(block).getAllByRole("button", { name: "Принять поставку" })).toHaveLength(6);
});

it("R7: «Принято, не разложено» places in the row: Enter writes the place, a refusal stays under the field", async () => {
  const toPlace = [1, 2].map((n) => ({ ...line, id: `p${n}`, legacy_id: `SM-P${n}`, name: `Провод ${n}`, article: "", status: "Принято", verdict: "Годен", grn: `PPM.26.00000${n}`, fact_quantity: "10", version: n + 2 }));
  const sent: [string, unknown][] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.endsWith("/place")) {
      const body = JSON.parse(String(init?.body));
      sent.push([path, body]);
      if (body.storage_location === "ЯЯ") return new Response(JSON.stringify({ detail: "Место: 1F4, 17C120…" }), { status: 422, headers: { "Content-Type": "application/json" } });
      return json({ line: { ...toPlace[0], storage_location: "1F4", warehouse_event_emitted: true } });
    }
    if (path.includes("preset=to_stock")) return json({ lines: sent.length > 1 ? [toPlace[1]] : toPlace, next_cursor: null });
    if (isQueue(path)) return json({ lines: [], next_cursor: null });
    return json({});
  });
  window.history.replaceState(null, "", `/?section=receiving&chip=${encodeURIComponent("Принято, не разложено")}`);
  render(<ReceivingPage />);
  const first = await screen.findByLabelText("Место: Провод 1, SM-P1");
  expect(screen.getByRole("button", { name: "Разложить: Провод 1, SM-P1" })).toBeDisabled();
  fireEvent.change(first, { target: { value: "ЯЯ" } });
  fireEvent.keyDown(first, { key: "Enter" });
  expect(await screen.findByText("Место: 1F4, 17C120…")).toBeInTheDocument();
  expect(first).toHaveValue("ЯЯ");
  expect(screen.queryByRole("dialog")).toBeNull(); // ввод в строке окно не открывает

  await waitFor(() => expect(screen.getByLabelText("Место: Провод 1, SM-P1")).toBeEnabled());
  fireEvent.change(screen.getByLabelText("Место: Провод 1, SM-P1"), { target: { value: "1f4" } });
  fireEvent.keyDown(screen.getByLabelText("Место: Провод 1, SM-P1"), { key: "Enter" });
  expect(screen.getByLabelText("Место: Провод 2, SM-P2")).toHaveFocus();
  expect(await screen.findByText("Разложено: 1 · последняя — Провод 1 → 1F4")).toBeInTheDocument();
  expect(sent.at(-1)).toEqual(["/api/receiving/p1/place", { version: 3, storage_location: "1f4" }]);
  await waitFor(() => expect(screen.queryByLabelText("Место: Провод 1, SM-P1")).toBeNull());
});

it("deep link «В пути» + line opens «Принять поставку» of the group with that line, once", async () => {
  mockDelivery(() => accepted([]));
  window.history.replaceState(null, "", `/?section=receiving&chip=${encodeURIComponent("В пути")}&line=${deliveryLines[2].id}`);
  render(<ReceivingPage />);
  const dialog = await screen.findByRole("dialog", { name: "Поставка: ИП Иванов" });
  expect(within(dialog).getByText("A-3 · Провод").closest("tr")).toHaveClass("hit");
  expect(screen.getByRole("button", { name: /^В пути/ })).toHaveAttribute("aria-pressed", "true");
  const address = new URLSearchParams(window.location.search);
  expect(address.get("line")).toBeNull(); // F5 второй раз окно не откроет
  expect(address.get("chip")).toBe("В пути");
  fireEvent.keyDown(dialog, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("deep link «Карантин» + line opens that line's window, also from the next page; a gone line says so", async () => {
  const held = { ...line, id: "q1", legacy_id: "SM-Q1", status: "Карантин" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("after=c1")) return json({ lines: [held], next_cursor: null });
    if (path.includes(`status=${encodeURIComponent("Карантин")}`)) return json({ lines: [{ ...held, id: "q0", legacy_id: "SM-Q0" }], next_cursor: "c1" });
    if (isQueue(path)) return json({ lines: [], next_cursor: null });
    return json({});
  });
  const open = (id: string) => window.history.replaceState(null, "", `/?section=receiving&chip=${encodeURIComponent("Карантин")}&line=${id}`);
  open("q1");
  const { unmount } = render(<ReceivingPage />);
  expect(await screen.findByRole("dialog", { name: "Входной контроль SM-Q1" })).toBeInTheDocument();
  unmount();
  open("gone");
  render(<ReceivingPage />);
  expect(await screen.findByText(/Строка из ссылки не найдена: в этой очереди её уже нет/)).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("deep link: a failed next page ends the search with a message instead of asking again and again", async () => {
  let pages = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("after=c1")) { pages += 1; return new Response(JSON.stringify({ detail: "Сервер занят" }), { status: 503, headers: { "Content-Type": "application/json" } }); }
    if (path.includes("status=")) return json({ lines: [{ ...line, id: "q0", legacy_id: "SM-Q0", status: "Карантин" }], next_cursor: "c1" });
    return json({ lines: [], next_cursor: null });
  });
  window.history.replaceState(null, "", `/?section=receiving&chip=${encodeURIComponent("Карантин")}&line=q9`);
  render(<ReceivingPage />);
  expect(await screen.findByText("Строка из ссылки не найдена: очередь загрузилась не целиком.")).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(pages).toBe(1);
  expect(new URLSearchParams(window.location.search).get("line")).toBeNull();
  expect(screen.getByText("SM-Q0")).toBeInTheDocument(); // загруженное остаётся
});

it("deep link without a chip (or an unknown one) stops after the first page of the history", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    paths.push(String(input));
    return json({ lines: [line], next_cursor: String(input).includes("preset=open") ? null : "c1" });
  });
  window.history.replaceState(null, "", "/?section=receiving&chip=nope&line=gone");
  render(<ReceivingPage />);
  expect(await screen.findByText(/Строка из ссылки не найдена/)).toBeInTheDocument();
  expect(paths.filter((path) => path.includes("after="))).toEqual([]);
});

it("a dimmed row of the previous chip opens no window, and an opened one does not come back with its chip", async () => {
  let arrive: (() => void) | undefined;
  const held = { ...line, id: "q1", legacy_id: "SM-Q1", status: "Карантин" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes(`status=${encodeURIComponent("Карантин")}`)) {
      await new Promise<void>((resolve) => { arrive = resolve; });
      return json({ lines: [held], next_cursor: null });
    }
    return isQueue(path) ? json({ lines: [line], next_cursor: null }) : json({});
  });
  render(<ReceivingPage />);
  await openRow();
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Закрыть окно" }));
  await openRow();
  await screen.findByRole("dialog", { name: "Входной контроль SM-20260921-01" });

  fireEvent.click(screen.getByRole("button", { name: /^Карантин/ }));
  expect(screen.queryByRole("dialog")).toBeNull(); // строка прежнего отбора
  await waitFor(() => expect(arrive).toBeDefined());
  await openRow(); // ещё на экране, приглушена
  expect(document.querySelector(".rcv-stale")).not.toBeNull();
  expect(screen.queryByRole("dialog")).toBeNull();
  arrive!();
  expect(await screen.findByText("SM-Q1")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
  await openRow("SM-Q1");
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Входной контроль SM-Q1" })).getByRole("button", { name: "Закрыть окно" }));

  fireEvent.click(screen.getByRole("button", { name: "Все" }));
  expect(await screen.findByText("SM-20260921-01")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull(); // прежнее окно само не всплывает
});

it("changing the grouping or the chip keeps the typed search and the ticked rows", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: orderLines, next_cursor: null }));
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByLabelText("Выбрать: CON-001 · Разъём, SM-20260921-02"));
  const search = () => screen.getByLabelText("Поиск: Очередь приёмки");
  fireEvent.change(search(), { target: { value: "0921-02" } });
  for (const change of [
    () => fireEvent.change(screen.getByLabelText("Группировать"), { target: { value: "supplier" } }),
    () => fireEvent.click(screen.getByRole("button", { name: "Принято, не разложено" })),
    () => fireEvent.change(screen.getByLabelText("Группировать"), { target: { value: "order" } }),
  ]) {
    change();
    expect(await screen.findByLabelText("Выбрать: CON-001 · Разъём, SM-20260921-02")).toBeChecked();
    expect(search()).toHaveValue("0921-02");
    expect(screen.queryByLabelText("Выбрать: CON-001 · Разъём, SM-20260921-01")).toBeNull();
  }
});

it("a new user who starts from the placing link gets each view's own columns", async () => {
  localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: orderLines, next_cursor: null }));
  window.history.replaceState(null, "", `/?section=receiving&chip=${encodeURIComponent("Принято, не разложено")}`);
  render(<ReceivingPage />);
  await screen.findByText(/^Заказ PO-001/, { selector: "strong" });
  const heads = () => screen.getAllByRole("columnheader").map((cell) => cell.textContent?.replace(/[▲▼↕]/g, "").trim()).filter(Boolean);
  expect(heads()).toEqual(["Наименование", "ГРН", "Факт", "Склад", "Место", "УПД", "Качество"]);
  fireEvent.click(screen.getByRole("button", { name: /^Все/ }));
  await waitFor(() => expect(heads()).toEqual(["Наименование", "Ожид. дата", "Заказано", "Статус", "УПД", "ГРН", "Качество"]));
  fireEvent.change(screen.getByLabelText("Группировать"), { target: { value: "" } });
  expect(heads()).toEqual(["Наименование", "Поставщик", "№ заказа", "Ожид. дата", "Заказано", "Статус", "УПД", "ГРН", "Качество"]);
});

it("a failed load says so with «Повторить» and claims neither «пока нет» nor zero counts", async () => {
  let fail = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (fail && isQueue(String(input))) return new Response(JSON.stringify({ detail: "Сервер занят" }), { status: 503, headers: { "Content-Type": "application/json" } });
    return json({ lines: [line], next_cursor: null });
  });
  render(<ReceivingPage />);
  expect(await screen.findByRole("button", { name: "Повторить" })).toBeInTheDocument();
  expect(screen.queryByText("Поставок для приёмки пока нет.")).toBeNull();
  expect(screen.queryByRole("button", { name: /В пути · / })).toBeNull();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("SM-20260921-01")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("R6: grouped by order the supplier and the order number are in the group line, not in columns; a kept layout moves over", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lines: orderLines, next_cursor: null }));
  render(<ReceivingPage />);
  await screen.findByText(/^Заказ PO-001/, { selector: "strong" });
  expect(screen.queryByRole("columnheader", { name: /^Поставщик/ })).toBeNull();
  expect(screen.getByRole("columnheader", { name: /^ID/ })).toBeInTheDocument(); // прежний выбор человека цел
  fireEvent.change(screen.getByLabelText("Группировать"), { target: { value: "" } });
  expect(await screen.findByRole("columnheader", { name: /^Поставщик/ })).toBeInTheDocument();
});
