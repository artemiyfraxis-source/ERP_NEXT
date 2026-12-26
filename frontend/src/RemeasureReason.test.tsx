import { createEvent, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { PageWindow } from "./PageWindow";
import { REMEASURE_PRESETS, RemeasureReasonForm, isRemeasureRefusal } from "./RemeasureReason";

// 0258, СТО ФРАК-002 п. 12.4.1: одна форма причины для пульта ВАЦ и панели ВАЦ ОТК.
function Form({ initial = "", submit = vi.fn(), cancel = vi.fn(), once }: { initial?: string; submit?: () => void; cancel?: () => void; once?: boolean }) {
  const [reason, setReason] = useState(initial);
  return <RemeasureReasonForm reason={reason} onReason={setReason} onSubmit={submit} onCancel={cancel}
    words={once ? { title: "Повтор меры", label: "Причина повтора", submit: "Повторить меру", presets: [], once } : undefined} />;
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

/** Клавиши подряд через `gap` мс туда, где фокус; непечатаемое — в `[…]`. Буква попадает в поле, Tab уводит на следующую кнопку, Enter и
 *  пробел на кнопке её нажимают — если клавишу никто не отменил, как в браузере. */
let clock = 10_000;
function keys(text: string[], gap: number, last = gap) {
  text.forEach((key, index) => {
    clock += index === text.length - 1 ? last : gap;
    const at = document.activeElement as HTMLElement, event = createEvent.keyDown(at, { key });
    Object.defineProperty(event, "timeStamp", { value: clock });
    if (!fireEvent(at, event)) return;
    if (key.length === 1 && at instanceof HTMLInputElement) fireEvent.change(at, { target: { value: at.value + key } });
    else if ((key === "Enter" || key === " ") && at instanceof HTMLButtonElement && !at.disabled) fireEvent.click(at);
    else if (key === "Enter" && at instanceof HTMLInputElement) fireEvent.submit(at.form!);
    else if (key === "Tab") [...document.querySelectorAll<HTMLButtonElement>(".vna-remeasure-row button")].find((button) => !button.disabled)?.focus();
  });
}
const CODE = [..."FRX.831K.KB2.3"], SCANNED = "Скан не принят: причину выбирают или пишут словами.";

it.each([["Enter", ["Enter"]], ["Tab и Enter", ["Tab", "Enter"]], ["пробел и Enter", [" ", "Enter"]], ["ничего", []]])("a scanned label is no reason, whatever it ends with (%s): nothing is typed, nothing is sent", (_name, tail) => {
  for (const [once, initial] of [[true, ""], [true, "Загрязнение соединителей"], [false, ""], [false, "Загрязнение соединителей"]] as const) {
    const submit = vi.fn();
    const view = render(<Form initial={initial} submit={submit} once={once} />);
    const field = screen.getByRole("textbox");
    keys([...CODE, ...tail], 8);
    expect(field).toHaveValue(initial);
    expect(field).toHaveFocus();
    expect(submit).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(SCANNED);
    keys([...CODE].flatMap((key) => /[A-Z]/.test(key) ? ["Shift", key] : [key]).concat("Enter"), 30, 400);   // радиосканер: Shift перед буквой — тоже клавиша, Enter отстал
    expect(submit).not.toHaveBeenCalled();
    clock += 2000;
    keys([..." руками"], 110);   // и дальше пишет человек
    expect(field).toHaveValue(`${initial} руками`);
    expect(screen.queryByRole("alert")).toBeNull();
    view.unmount();
  }
});

it("the second end of a scan that lags behind the first does not send a reason typed before it; a person does, a second later", () => {
  for (const [first, lag] of [["Tab", 400], [" ", 400], ["Tab", 900]] as const) {
    const submit = vi.fn();
    const view = render(<Form initial="Загрязнение соединителей" submit={submit} />);
    clock += 2000;
    keys([...CODE, first], 8);
    keys(["Enter"], lag);
    expect(submit).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox")).toHaveFocus();
    keys(["Enter"], 1100);
    expect(submit).toHaveBeenCalledTimes(1);
    view.unmount();
  }
  const submit = vi.fn();
  render(<Form initial="Загрязнение" submit={submit} />);
  clock += 2000;
  keys([...CODE, "Tab"], 8);
  keys(["Enter"], 600);
  expect(submit).not.toHaveBeenCalled();
  keys(["Enter"], 600);   // секунда — от первого конца: повторные нажатия её не продлевают
  expect(submit).toHaveBeenCalledTimes(1);
  submit.mockClear();
  clock += 2000;
  keys([...CODE, "Enter"], 8);
  keys([..." ещё"].slice(1), 110);
  keys(["Enter"], 110);   // после скана дописали руками — Enter уже свой, секунду не ждёт
  expect(submit).toHaveBeenCalledTimes(1);
});

it("a person types as before: slowly, two keys at once, and in a hurry on a page that was busy", () => {
  const submit = vi.fn();
  render(<Form submit={submit} />);
  const field = screen.getByRole("textbox");
  clock += 2000;
  keys([..."гря"], 45);   // три клавиши подряд — ещё не скан
  clock += 120;
  keys([..."зь"], 90);
  expect(field).toHaveValue("грязь");
  expect(screen.queryByRole("alert")).toBeNull();
  keys(["Enter"], 90);   // «Измерить заново»: Enter отвечает, как прежде
  expect(submit).toHaveBeenCalledTimes(1);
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
