import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";

/* «ЭТК: правка размеров» (наладчик, владелец 20.11.2026): зачистку резки провода правит наладчик — своим запросом, без
   «Править операцию»; остальное в ЭТК остаётся технологу. */

function principal(permissions: Record<string, string>): Principal {
  return { user: { id: "u", email: "t@x.ru", name: "Слава", department: "" }, roles: [], permissions } as Principal;
}

function card(status = "Выдана"): ProjectTechcard {
  return { id: "t", version: 3, project: "708К.", item_index: "КБ1", product_name: "Жгут", revision: 1, status,
    manual_operation_keys: [], document: {
      kit: { part_quantity: "10" },
      operations: [{
        position: 1, code: "CUT_WIRE", connector: "1", side: "", type: "cutWireStrip", title: "Резка с разделкой",
        fields: { strip: { a: true, b: false, lenA: "5", lenB: "", modeA: "full", modeB: "" } },
        card: { name: "Резка", safety: "", defects: "", steps: [{ number: "1", kind: "Операция", text: "Отрезать провод", tolerance: "" }], tooling: [] },
        components: [], semis: [], result: [], time: [],
      }],
    } } as unknown as ProjectTechcard;
}

function mockFetch() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const body = String(input).endsWith("/sizes") && init?.method === "PATCH" ? { ...card(), version: 4, revision: 2 } : { items: [] };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}

afterEach(() => vi.restoreAllMocks());

it("the setter saves the strip size of a wire cut through its own request, the operation edit stays closed", async () => {
  const fetch = mockFetch();
  const changed = vi.fn();
  render(<EtkSheet card={card()} principal={principal({ techcards: "view", etksizes: "edit" })} onChange={changed} />);

  // «У станка»: в шапке операции размеров нет; правка — в «Полном по СТО».
  expect(screen.queryByLabelText("Зачистка начала (сторона А), мм")).toBeNull();
  fireEvent.click(screen.getByRole("radio", { name: "Полный по СТО" }));
  expect(screen.queryByRole("button", { name: "Править операцию" })).toBeNull();
  expect(screen.queryByLabelText("Зачистка конца (сторона В), мм")).toBeNull(); // the end is not stripped
  const save = screen.getByRole("button", { name: "Сохранить размеры — ревизия 2" });
  expect(save).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Зачистка начала (сторона А), мм"), { target: { value: "5,5" } });
  fireEvent.click(save);

  await waitFor(() => expect(changed).toHaveBeenCalled());
  const patch = fetch.mock.calls.find(([, init]) => init?.method === "PATCH");
  expect(String(patch?.[0])).toMatch(/\/api\/techcards\/projects\/t\/operations\/.+\/sizes$/);
  expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ version: 3, strip_front_mm: "5,5" });
});

it("a reader of the ETK, a draft ETK and a setter without «Техкарты проектов» show no size form", () => {
  mockFetch();
  const { unmount } = render(<EtkSheet card={card()} principal={principal({ techcards: "view" })} onChange={() => undefined} />);
  expect(screen.queryByLabelText("Зачистка начала (сторона А), мм")).toBeNull();
  unmount();
  const draft = render(<EtkSheet card={card("Черновик")} principal={principal({ techcards: "view", etksizes: "edit" })} onChange={() => undefined} />);
  expect(screen.queryByLabelText("Зачистка начала (сторона А), мм")).toBeNull();
  draft.unmount();
  // Without «Техкарты проектов» the right alone opens nothing (the server answers 403 too).
  render(<EtkSheet card={card()} principal={principal({ erptctpl: "view", etksizes: "edit" })} onChange={() => undefined} />);
  expect(screen.queryByLabelText("Зачистка начала (сторона А), мм")).toBeNull();
});

it("карта с буквами «А/Б»: поле — «сторона Б»; отказ сервера, который зовёт сторону прежней «В», встаёт под это же поле", async () => {
  const base = card(), operation = (base.document as unknown as { operations: Array<Record<string, unknown>> }).operations[0];
  Object.assign(operation, { endLetters: "АБ", fields: { strip: { a: true, b: true, lenA: "5", lenB: "4" } } });
  for (const letter of ["В", "Б"]) {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => (String(input).endsWith("/sizes") && init?.method === "PATCH"
      ? new Response(JSON.stringify({ detail: `Зачистка конца (сторона ${letter}): больше длины реза` }), { status: 422, headers: { "Content-Type": "application/json" } })
      : new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } })));
    const { unmount } = render(<EtkSheet card={base} principal={principal({ techcards: "view", etksizes: "edit" })} onChange={() => undefined} />);
    fireEvent.click(screen.getByRole("radio", { name: "Полный по СТО" }));
    expect(screen.queryByLabelText("Зачистка конца (сторона В), мм")).toBeNull();
    const field = screen.getByLabelText("Зачистка конца (сторона Б), мм");
    fireEvent.change(field, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: /Сохранить размеры/ }));
    await waitFor(() => expect(field).toHaveAttribute("aria-invalid", "true"));
    expect(document.getElementById(field.getAttribute("aria-describedby")!)).toHaveTextContent(/^больше длины реза$/);
    unmount();
    vi.restoreAllMocks();
    window.localStorage.clear();
  }
});
