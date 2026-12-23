import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { PageWindow } from "./PageWindow";
import { REMEASURE_PRESETS, RemeasureReasonForm, isRemeasureRefusal } from "./RemeasureReason";

// 0258, СТО ФРАК-002 п. 12.4.1: одна форма причины для пульта ВАЦ и панели ВАЦ ОТК.
function Form({ initial = "", submit = vi.fn(), cancel = vi.fn() }: { initial?: string; submit?: () => void; cancel?: () => void }) {
  const [reason, setReason] = useState(initial);
  return <RemeasureReasonForm reason={reason} onReason={setReason} onSubmit={submit} onCancel={cancel} />;
}

it("fills the reason from a large preset chip, focuses the field and submits only a non-blank reason", () => {
  const submit = vi.fn();
  render(<Form submit={submit} />);
  const field = screen.getByLabelText("Причина повторного измерения");
  expect(field).toHaveFocus();
  const go = screen.getByRole("button", { name: "Измерить заново" });
  expect(go).toBeDisabled();
  fireEvent.change(field, { target: { value: "   " } });   // whitespace only is no reason
  expect(go).toBeDisabled();
  // A short label on the chip (one row on the tablet), the full reason in the field and in the tooltip.
  const chip = screen.getByRole("button", { name: REMEASURE_PRESETS[1].label });
  expect(chip).toHaveAttribute("title", REMEASURE_PRESETS[1].text);
  fireEvent.click(chip);
  expect(screen.getByLabelText("Причина повторного измерения")).toHaveValue(REMEASURE_PRESETS[1].text);
  expect(chip).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(screen.getByRole("button", { name: "Измерить заново" }));
  expect(submit).toHaveBeenCalledTimes(1);
});

it("asks in the words it is given: the repeat of a measure of the monthly check of the VNA", () => {
  const onReason = vi.fn();
  render(<RemeasureReasonForm reason="" onReason={onReason} onSubmit={vi.fn()} onCancel={vi.fn()}
    words={{ title: "Повтор меры", label: "Причина повтора", submit: "Повторить меру", presets: [{ label: "Не та мера", text: "Подключена не та мера" }] }} />);
  const form = screen.getByRole("form", { name: "Повтор меры" });
  expect(form.querySelectorAll("button")).toHaveLength(3);
  expect(screen.getByLabelText("Причина повтора")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Повторить меру" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Не та мера" }));
  expect(onReason).toHaveBeenCalledWith("Подключена не та мера");
});

it("a scan is no answer where the thing is done once: Enter in the field sends nothing there, and sends as before elsewhere", () => {
  const words = { title: "Повтор меры", label: "Причина повтора", submit: "Повторить меру", presets: [], once: true };
  const { rerender } = render(<RemeasureReasonForm reason="PPM.26.000009" onReason={vi.fn()} onSubmit={vi.fn()} onCancel={vi.fn()} words={words} />);
  const allowed = () => fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });   // false — отправку формы отменили
  expect(allowed()).toBe(false);
  expect(fireEvent.keyDown(screen.getByRole("button", { name: "Повторить меру" }), { key: "Enter" })).toBe(true);
  rerender(<RemeasureReasonForm reason="Затяжка" onReason={vi.fn()} onSubmit={vi.fn()} onCancel={vi.fn()} />);
  expect(allowed()).toBe(true);
});

it("cancels with Escape and with a normal «Отмена» button", () => {
  const cancel = vi.fn();
  render(<Form initial="загрязнение" cancel={cancel} />);
  fireEvent.keyDown(screen.getByLabelText("Причина повторного измерения"), { key: "Escape" });
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(cancel).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("button", { name: "Отмена" })).not.toHaveClass("link-button");
});

it("recognises the server's «only with a reason» refusal by its code", () => {
  expect(isRemeasureRefusal(new ApiError("x", 409, { code: "remeasure_reason", message: "…" }))).toBe(true);
  expect(isRemeasureRefusal(new ApiError("x", 409, { code: "stale", message: "…" }))).toBe(false);
  expect(isRemeasureRefusal(new Error("remeasure_reason"))).toBe(false);
});

// Ревью #1273: форма — слой над окном (`data-esc-layer`): первый Esc закрывает только форму, окно изделия ОТК остаётся;
// второй Esc закрывает окно.
function InWindow({ closeWindow }: { closeWindow: () => void }) {
  const [asked, setAsked] = useState(true);
  const [reason, setReason] = useState("загрязнение");
  return <PageWindow label="Изделие FRX.831К.КБ1.3" close={closeWindow}>
    {asked ? <RemeasureReasonForm reason={reason} onReason={setReason} onSubmit={() => {}} onCancel={() => setAsked(false)} />
      : <p>Форма закрыта</p>}
  </PageWindow>;
}

it("Esc in the form inside a window closes only the form; the next Esc closes the window", () => {
  const closeWindow = vi.fn();
  render(<InWindow closeWindow={closeWindow} />);
  fireEvent.keyDown(screen.getByLabelText("Причина повторного измерения"), { key: "Escape" });
  expect(screen.queryByRole("form", { name: "Повторное измерение" })).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "Изделие FRX.831К.КБ1.3" })).toBeInTheDocument();
  expect(closeWindow).not.toHaveBeenCalled();
  fireEvent.keyDown(screen.getByText("Форма закрыта"), { key: "Escape" });
  expect(closeWindow).toHaveBeenCalledTimes(1);
});
