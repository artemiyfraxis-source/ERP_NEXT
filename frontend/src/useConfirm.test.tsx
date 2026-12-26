import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PageWindow } from "./PageWindow";
import { useConfirm, useConfirmReason, type ConfirmQuestion, type ReasonQuestion } from "./useConfirm";

afterEach(() => cleanup());

const question: ConfirmQuestion = { title: "Отгрузить 614К.1?", text: "Остаток спишется сразу.", action: "Отгрузить 30 шт" };

function Screen({ ask = question, answered }: { ask?: ConfirmQuestion; answered: (yes: boolean) => void }) {
  const [confirm, confirmWindow] = useConfirm();
  return <><button type="button" onClick={() => void confirm(ask).then(answered)}>Отгрузить…</button>{confirmWindow}</>;
}
const open = () => { const button = screen.getByRole("button", { name: "Отгрузить…" }); button.focus(); fireEvent.click(button); return button; };
const press = (name: string) => act(async () => { fireEvent.click(screen.getByRole("button", { name })); });

it("спрашивает окном: заголовок, текст, кнопка-глагол; фокус на «Отмена»", () => {
  render(<Screen answered={vi.fn()} />);
  expect(screen.queryByRole("dialog")).toBeNull();
  open();
  const dialog = screen.getByRole("dialog", { name: "Отгрузить 614К.1?" });
  expect(dialog).toHaveAttribute("data-size", "confirm");
  expect(dialog).toHaveTextContent("Остаток спишется сразу.");
  expect(screen.getByRole("button", { name: "Отмена" })).toHaveFocus();
  expect(screen.getByRole("button", { name: "Отгрузить 30 шт" }).className).toBe("primary");
});

it("true — только по кнопке действия, окно закрывается, фокус возвращается", async () => {
  const answered = vi.fn();
  render(<Screen answered={answered} />);
  const opener = open();
  await press("Отгрузить 30 шт");
  expect(answered.mock.calls).toEqual([[true]]);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(opener).toHaveFocus();
});

it("«Отмена» и Esc — false; следующий вопрос снова открывается", async () => {
  const answered = vi.fn();
  render(<Screen answered={answered} />);
  open();
  await press("Отмена");
  open();
  await act(async () => { fireEvent.keyDown(document.activeElement!, { key: "Escape" }); });
  expect(answered.mock.calls).toEqual([[false], [false]]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("красная кнопка — только когда попросили", () => {
  render(<Screen ask={{ ...question, danger: true }} answered={vi.fn()} />);
  open();
  expect(screen.getByRole("button", { name: "Отгрузить 30 шт" }).className).toBe("primary danger");
});

it("экран закрыли с открытым вопросом — false, ожидание не висит", async () => {
  const answered = vi.fn();
  const view = render(<Screen answered={answered} />);
  open();
  await act(async () => { view.unmount(); });
  expect(answered.mock.calls).toEqual([[false]]);
});

it("второй вопрос поверх открытого не заменяет первый: сразу false", async () => {
  const answered = vi.fn();
  render(<Screen answered={answered} />);
  open();
  await act(async () => { fireEvent.click(screen.getByText("Отгрузить…")); });
  expect(answered.mock.calls).toEqual([[false]]);
  await press("Отгрузить 30 шт");
  expect(answered.mock.calls).toEqual([[false], [true]]);
});

it("вопрос из окна: Esc закрывает только вопрос", async () => {
  const answered = vi.fn(); const close = vi.fn();
  render(<PageWindow label="Поставка" close={close}><Screen answered={answered} /></PageWindow>);
  open();
  await act(async () => { fireEvent.keyDown(document.activeElement!, { key: "Escape" }); });
  expect(answered.mock.calls).toEqual([[false]]);
  expect(close).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog", { name: "Поставка" })).toBeInTheDocument();
});

it("вопрос после закрытия экрана — сразу false, обещание не висит", async () => {
  let ask: ((next: ConfirmQuestion) => Promise<boolean>) | null = null;
  function Keeper() { const [confirm, node] = useConfirm(); ask = confirm; return node; }
  render(<Keeper />).unmount();
  await expect(ask!(question)).resolves.toBe(false);
});

it("скан, пока открыт вопрос, — не ответ: ни «Отмена», ни действие; человек отвечает Enter и Esc как всегда", async () => {
  const answered = vi.fn();
  let now = 1_000_000;
  const clock = vi.spyOn(Date, "now").mockImplementation(() => now);
  render(<Screen answered={answered} />);
  open();
  for (const name of ["Отмена", "Отгрузить 30 шт"]) {
    const button = screen.getByRole("button", { name });
    for (const key of "PPM.26.000009") fireEvent.keyDown(button, { key });
    // `false` — браузер кнопку не нажмёт.
    await act(async () => { expect(fireEvent.keyDown(button, { key: "Enter" })).toBe(false); });
  }
  expect(answered).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog", { name: "Отгрузить 614К.1?" })).toHaveTextContent("Скан не принят — ответьте на вопрос и отсканируйте ещё раз.");
  now += 300;  // человек
  expect(fireEvent.keyDown(screen.getByRole("button", { name: "Отгрузить 30 шт" }), { key: "Enter" })).toBe(true);
  clock.mockRestore();
  await act(async () => { fireEvent.keyDown(document.activeElement!, { key: "Escape" }); });
  expect(answered.mock.calls).toEqual([[false]]);
});

const withReason: ReasonQuestion = { title: "Аннулировать проверку?", text: "Отменить нельзя.", action: "Аннулировать", danger: true,
  reason: { label: "Причина", min: 10, max: 500, placeholder: "например: …" } };

function ReasonScreen({ ask = withReason, answered }: { ask?: ReasonQuestion; answered: (reason: string | null) => void }) {
  const [askReason, reasonWindow] = useConfirmReason();
  return <><button type="button" onClick={() => void askReason(ask).then(answered)}>Отгрузить…</button>{reasonWindow}</>;
}
const field = () => screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Причина" });

it("причина обязательна: короткую поле не пропускает и говорит, сколько не хватает; ответ — одной строкой", async () => {
  const answered = vi.fn();
  render(<ReasonScreen answered={answered} />);
  open();
  expect(screen.getByRole("dialog", { name: "Аннулировать проверку?" })).toHaveAttribute("data-size", "confirm");
  fireEvent.change(field(), { target: { value: "  мало " } });
  expect(screen.queryByRole("alert")).toBeNull();   // пока печатают — не ошибка
  await press("Аннулировать");
  expect(screen.getByRole("alert")).toHaveTextContent("Не короче 10 знаков: нужно ещё 6");
  expect(field()).toHaveFocus();
  expect(field()).toHaveAttribute("aria-invalid", "true");
  expect(answered).not.toHaveBeenCalled();
  fireEvent.change(field(), { target: { value: " предел \n не  учитывал потерь " } });
  expect(screen.queryByRole("alert")).toBeNull();
  await press("Аннулировать");
  expect(answered.mock.calls).toEqual([["предел не учитывал потерь"]]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("набранное не пропадает молча: «Отмена» и Esc спрашивают, пустое окно закрывается сразу", async () => {
  const answered = vi.fn();
  render(<ReasonScreen answered={answered} />);
  open();
  await press("Отмена");
  expect(answered.mock.calls).toEqual([[null]]);
  open();
  fireEvent.change(field(), { target: { value: "причина" } });
  await press("Отмена");
  await press("Остаться");
  expect(field()).toHaveValue("причина");
  await act(async () => { fireEvent.keyDown(field(), { key: "Escape" }); });
  await press("Закрыть без сохранения");
  expect(answered.mock.calls).toEqual([[null], [null]]);
});

it("скан печатается в поле причины и ответом не становится", async () => {
  const answered = vi.fn();
  render(<ReasonScreen answered={answered} />);
  open();
  for (const key of "PPM.26.000009") fireEvent.keyDown(field(), { key });
  fireEvent.change(field(), { target: { value: "PPM.26.000009" } });
  await act(async () => { fireEvent.keyDown(field(), { key: "Enter" }); });
  expect(screen.getByRole("dialog", { name: "Аннулировать проверку?" })).toBeInTheDocument();
  expect(answered).not.toHaveBeenCalled();
});

it("прошлая причина стоит в поле, и закрыть её нетронутой можно без вопроса", async () => {
  const answered = vi.fn();
  render(<ReasonScreen ask={{ ...withReason, reason: { ...withReason.reason, initial: "мера была грязной" } }} answered={answered} />);
  open();
  expect(field()).toHaveValue("мера была грязной");
  await press("Отмена");
  expect(answered.mock.calls).toEqual([[null]]);
});
