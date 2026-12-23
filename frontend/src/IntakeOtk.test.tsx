import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { IntakeCardWindow } from "./IntakeCardWindow";
import { ActState, OtkFactsText } from "./IntakeOtk";
import { IntakeWindow, RollbackActWindow } from "./IntakeWindow";
import type { IntakeAct, IntakeRow, OtkFacts } from "./productionIntakeApi";

afterEach(() => cleanup());
const plain = (node: HTMLElement) => node.textContent?.replace(/\u00a0/g, " ");

const act = (over: Partial<IntakeAct> = {}): IntakeAct => ({ grn: "FRX.26.000014", quantity: "10", received_at: "2026-12-20T09:00:00", location: "A1", grn_contract_version: 1,
  quality_state: "RELEASED", quality_basis: "Приёмка из производства", ...over });
const otk = (over: Partial<OtkFacts> = {}): OtkFacts => ({ accepted: 8, rework: 1, rejected: 1, undecided: 0, cancelled: 0, excess: "0", outside: "0", ...over });
const row = (over: Partial<IntakeRow> = {}) => ({ project: "814К.2", customer: "Заказчик", deadline: null, item_index: "КБ1", name: "Жгут", unit: "шт", stage: "Готово",
  project_stage: "Готово", needed: "10", launched: "10", delivered: "10", accepted: "10", packed: "0", sent: "0", remaining: "5", good_id: "g", good_version: 1, grn: null,
  location: "", pack_permission_remaining: "0", tasks: [], acts: [act()], ...over }) as IntakeRow;
const RIGHTS = { canEdit: true, canHistory: false, canWarehouse: true, canRollback: false };

function openCard(kb: IntakeRow, acts: IntakeAct[] = [act()]) {
  render(<IntakeCardWindow card={{ id: "c", column: "accepted", group: "accepted", project: "814К.2", customer: "Заказчик", kbs: [kb], started: [], blockers: [], action: null } as never}
    rights={RIGHTS} focus={null} busy={false} docLink={() => null} piecesReady={() => 0} shares={() => acts.map((item) => ({ grn: item.grn, quantity: Number(item.quantity), act: item })) as never}
    onAccept={vi.fn()} onAction={vi.fn()} onShipment={vi.fn()} onHistory={vi.fn()} onConflict={vi.fn()} onDelivery={vi.fn()} onRollback={vi.fn()} onPrintLabel={vi.fn()} close={vi.fn()} />);
  return [...document.querySelectorAll<HTMLElement>('td[data-label="ОТК"]')];
}

it("карточка: акт ГП — нейтральное «Принято складом», не «ГОДЕН ✓»; решения ОТК — обычной строкой, один раз на КБ", () => {
  const cells = openCard(row({ otk: otk() }), [act(), act({ grn: "FRX.26.000015" })]);
  expect(screen.queryByText(/ГОДЕН/)).toBeNull();
  expect(screen.getAllByText("Принято складом").map((chip) => chip.dataset.tone)).toEqual(["neutral", "neutral"]);
  expect(cells.map(plain)).toEqual(["принято 8 · на доработке 1 · брак 1 · без решения 0", ""]);
  expect(cells[0].querySelector(".tone-warn, .tone-danger, .tone-ok")).toBeNull();
});

it("карточка: КБ без изделий в ERP — нейтрально «в ERP не ведётся», не предупреждение", () => {
  const [cell] = openCard(row({ otk: null }));
  expect(cell.textContent).toBe("в ERP не ведётся");
  expect(cell.querySelector(".tone-warn")).toBeNull();
});

it("карточка: брак точно среди принятого — янтарная строка с объяснением", () => {
  const [cell] = openCard(row({ otk: otk({ excess: "1" }) }));
  const line = within(cell).getByTitle(/^Среди принятого складом есть изделия на доработке или с браком ОТК/);
  expect(line).toHaveClass("tone-warn");
  expect(plain(line)).toBe("принято 8 · на доработке 1 · брак 1 · без решения 0 · принято складом на 1 больше, чем годных");
});

it("карточка: часть КБ сделана вне заданий ERP — строка нейтральна и называет эти штуки", () => {
  const [cell] = openCard(row({ otk: otk({ outside: "3" }) }));
  expect(plain(cell)).toBe("принято 8 · на доработке 1 · брак 1 · без решения 0 · 3 шт вне заданий ERP");
  expect(cell.querySelector(".tone-warn, [title]")).toBeNull();
});

it("карточка: изделия отменённых заданий — строка нейтральна и называет их", () => {
  const [cell] = openCard(row({ otk: otk({ cancelled: 5 }) }));
  expect(plain(cell)).toBe("принято 8 · на доработке 1 · брак 1 · без решения 0 · 5 шт из отменённых заданий");
  expect(cell.querySelector(".tone-warn, [title]")).toBeNull();
});

it("ответ старого сервера без `otk`: окна открываются, про ОТК — «—», а не «не ведётся»", () => {
  const [cell] = openCard(row());
  expect(cell.textContent).toBe("—");
  cleanup();
  render(<IntakeWindow rows={[row()]} close={vi.fn()} onDone={vi.fn()} />);
  expect(screen.queryByText("в ERP не ведётся")).toBeNull();
});

it("акт приёмки: «Принято складом» и строка ОТК вместо «ГОДЕН ✓»; исторический акт без состояния — без чипа", () => {
  const view = render(<RollbackActWindow row={row({ otk: otk({ excess: "1" }) })} act={act()} onStock={10} close={vi.fn()} onDone={vi.fn()} />);
  expect(screen.queryByText(/ГОДЕН/)).toBeNull();
  expect(screen.getByText("Принято складом")).toHaveAttribute("data-tone", "neutral");
  expect(screen.getByText(/брак 1/)).toHaveClass("tone-warn");
  view.unmount();
  render(<ActState act={act({ grn_contract_version: null, quality_state: null })} />);
  expect(document.querySelector(".status-chip")).toBeNull();
});

it("окно приёмки: решения ОТК видны до приёмки и ничего не запрещают", () => {
  render(<IntakeWindow rows={[row({ otk: otk({ excess: "1" }) }), row({ item_index: "КБ2", otk: null })]} close={vi.fn()} onDone={vi.fn()} />);
  expect(screen.getByRole("columnheader", { name: "ОТК" })).toBeInTheDocument();
  expect(screen.getByText(/брак 1/)).toHaveClass("tone-warn");
  expect(screen.getByText("в ERP не ведётся")).toHaveClass("muted");
  expect(screen.getByRole("button", { name: /^Принять на склад/ })).toBeEnabled();
});

it("тысячи изделий — с разделителем разрядов", () => {
  render(<OtkFactsText row={{ unit: "шт", otk: otk({ accepted: 1200 }) }} />);
  expect(screen.getByText(/^принято 1\s200 · /)).toBeInTheDocument();
});
