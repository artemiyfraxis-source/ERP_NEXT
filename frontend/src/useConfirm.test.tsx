import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PageWindow } from "./PageWindow";
import { useConfirm, type ConfirmQuestion } from "./useConfirm";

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
