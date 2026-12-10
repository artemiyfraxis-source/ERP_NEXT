import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { useUnsavedGuard } from "./EditSection";
import { IntakeCardWindow } from "./IntakeCardWindow";

afterEach(() => cleanup());

/** A card without a shipment (production column): the window has no shipment data, only the KB list. */
const CARD = { id: "c1", column: "production", group: "started", project: "800К.1", customer: "Тест", kbs: [], started: [], blockers: [], action: null } as never;
const RIGHTS = { canEdit: true, canHistory: false, canWarehouse: false, canRollback: false };

function Host() {
  const [open, setOpen] = useState(true);
  useUnsavedGuard(true, "Правка", undefined);
  return open ? <IntakeCardWindow card={CARD} rights={RIGHTS} focus={null} busy={false} docLink={() => null} piecesReady={() => 0}
    onAccept={vi.fn()} shares={() => []} onAction={vi.fn()} onShipment={vi.fn()} onHistory={vi.fn()} onConflict={vi.fn()} onDelivery={vi.fn()}
    onRollback={vi.fn()} onPrintLabel={vi.fn()} close={() => setOpen(false)} /> : <p>закрыто</p>;
}

it("a card without a shipment: «Закрыть» over an unsaved edit shows the question once, and leaving closes the card", async () => {
  render(<Host />);
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(await screen.findAllByRole("button", { name: "Уйти без сохранения" })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
  expect(screen.queryByText("закрыто")).toBeNull();
  fireEvent.click(screen.getAllByRole("button", { name: "Закрыть окно" })[0]);
  fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
  await waitFor(() => expect(screen.getByText("закрыто")).toBeInTheDocument());
});
