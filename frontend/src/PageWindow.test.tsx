import { cleanup, createEvent, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { InlineField } from "./InlineField";
import { PageWindow, sizeOfWidth } from "./PageWindow";

afterEach(() => cleanup());

describe("PageWindow", () => {
  it("Esc с <body> закрывает окно (фокус упал после поля на месте)", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}><button>внутри</button></PageWindow>);
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("закрывает только верхнее окно", () => {
    const lower = vi.fn(); const upper = vi.fn();
    render(<><PageWindow label="Нижнее" close={lower}>a</PageWindow><PageWindow label="Верхнее" close={upper}>b</PageWindow></>);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(upper).toHaveBeenCalledTimes(1);
    expect(lower).not.toHaveBeenCalled();
  });

  it("Esc внутри окна не срабатывает дважды", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}><button>внутри</button></PageWindow>);
    fireEvent.keyDown(screen.getByText("внутри"), { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("после Esc в поле фокус на карандаше, второй Esc закрывает окно", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}>
      <InlineField name="n" label="№ УПД" value="" editable onSave={async () => undefined} /></PageWindow>);
    fireEvent.click(screen.getByRole("button", { name: "Изменить: № УПД" }));
    fireEvent.keyDown(screen.getByRole("textbox", { name: "№ УПД" }), { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Изменить: № УПД" })).toHaveFocus();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("чужой слой над окном: первый Esc закрывает слой, второй — окно", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}>a</PageWindow>);
    const layer = document.createElement("div");
    layer.className = "dialog-overlay";
    document.body.appendChild(layer);
    const onEsc = (event: KeyboardEvent) => { if (event.key === "Escape") layer.remove(); };
    document.addEventListener("keydown", onEsc);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(layer.isConnected).toBe(false);
    expect(close).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
    document.removeEventListener("keydown", onEsc);
  });

  it("слой с data-esc-layer и role=menu не даёт окну закрыться", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}>a</PageWindow>);
    for (const attrs of [{ "data-esc-layer": "" }, { role: "menu" }]) {
      const layer = document.createElement("div");
      Object.entries(attrs).forEach(([key, value]) => layer.setAttribute(key, value));
      document.body.appendChild(layer);
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(close).not.toHaveBeenCalled();
      layer.remove();
    }
  });

  it("ввод через IME не закрывает окно", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}>a</PageWindow>);
    fireEvent.keyDown(document.body, { key: "Escape", isComposing: true });
    expect(close).not.toHaveBeenCalled();
  });

  it("вложенная пара: верхнее — последнее в документе, а не по порядку эффектов", () => {
    const lower = vi.fn(); const upper = vi.fn();
    const tree = (open: boolean) => <PageWindow label="Нижнее" close={lower}>
      {open && <PageWindow label="Вложенное" close={upper}>b</PageWindow>}</PageWindow>;
    const view = render(tree(false));
    view.rerender(tree(true)); // вложенное открыли позже нижнего
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(upper).toHaveBeenCalledTimes(1);
    expect(lower).not.toHaveBeenCalled();
  });

  it("палитра перед оверлеем в документе, фокус в её поле: Esc окно не закрывает", () => {
    const close = vi.fn();
    const palette = document.createElement("div");
    palette.className = "palette-scrim";
    palette.innerHTML = '<div class="palette" role="dialog"><input aria-label="Поиск" /></div>';
    document.body.appendChild(palette);
    render(<PageWindow label="Карточка" close={close}>a</PageWindow>);
    document.body.insertBefore(palette, document.body.firstChild);
    const input = palette.querySelector("input")!;
    input.focus();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    palette.remove();
  });

  it("фокус на body, попап role=dialog внутри окна: окно остаётся, попап цел", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}><div role="dialog" aria-label="Попап">p</div></PageWindow>);
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Попап" })).toBeInTheDocument();
  });

  it("слой внутри нижнего окна верхнее не удерживает", () => {
    const lower = vi.fn(); const upper = vi.fn();
    const tree = (open: boolean) => <PageWindow label="Нижнее" close={lower}><div role="listbox">l</div>
      {open && <PageWindow label="Верхнее" close={upper}>b</PageWindow>}</PageWindow>;
    const view = render(tree(false));
    view.rerender(tree(true));
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(upper).toHaveBeenCalledTimes(1);
  });

  // Стандарт окон 09.12.2026 §3: окно действия встаёт на место окна, из которого его открыли, и возвращает в него;
  // поверх окна — только подтверждение.
  it("окно действия прячет окно, из которого открыто, и возвращает его с фокусом на кнопке; подтверждение — поверх", async () => {
    function Tree({ action, confirm }: { action: boolean; confirm: boolean }) {
      return <PageWindow label="Рабочее место" close={() => {}}>
        <button>Брак…</button>
        {action && <PageWindow label="Брак" close={() => {}} replace><button>Записать</button></PageWindow>}
        {confirm && <PageWindow label="Точно?" close={() => {}}>да</PageWindow>}
      </PageWindow>;
    }
    const view = render(<Tree action={false} confirm={false} />);
    const opener = screen.getByRole("button", { name: "Брак…" });
    opener.focus();
    view.rerender(<Tree action confirm={false} />);
    expect(screen.queryByRole("dialog", { name: "Рабочее место" })).not.toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Брак" })).toBeInTheDocument();
    view.rerender(<Tree action={false} confirm={false} />);
    expect(screen.getByRole("dialog", { name: "Рабочее место" })).toBeInTheDocument();
    expect(document.activeElement).toBe(opener);
    view.rerender(<Tree action={false} confirm />);
    expect(screen.getByRole("dialog", { name: "Рабочее место" })).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Точно?" })).toBeInTheDocument();
  });

  it("`hidden` прячет окно, пока на его месте окно соседа, и возвращает фокус на кнопку, с которой ушли", async () => {
    const tree = (hidden: boolean) => <><PageWindow label="Проект" close={() => {}} hidden={hidden}><button>Карточка задания</button></PageWindow>
      {hidden && <PageWindow label="Задание" close={() => {}}>карточка</PageWindow>}</>;
    const view = render(tree(false));
    const opener = screen.getByRole("button", { name: "Карточка задания" });
    opener.focus();
    view.rerender(tree(true));
    expect(screen.queryByRole("dialog", { name: "Проект" })).not.toBeInTheDocument();
    view.rerender(tree(false));
    expect(screen.getByRole("dialog", { name: "Проект" })).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(document.activeElement).toBe(opener);
  });

  it("Esc при спрятанном окне закрывает только видимое окно действия, и с <body> тоже", () => {
    const lower = vi.fn(); const upper = vi.fn();
    render(<PageWindow label="Рабочее место" close={lower}><PageWindow label="Брак" close={upper} replace>b</PageWindow></PageWindow>);
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(upper).toHaveBeenCalledTimes(1);
    expect(lower).not.toHaveBeenCalled();
  });

  it("возвращает прокрутку спрятанного окна и его частей", () => {
    function Tree({ action }: { action: boolean }) {
      return <PageWindow label="Рабочее место" close={() => {}}>
        <div data-testid="list" style={{ overflow: "auto" }}>список</div>
        {action && <PageWindow label="Брак" close={() => {}} replace>b</PageWindow>}
      </PageWindow>;
    }
    const view = render(<Tree action={false} />);
    const list = screen.getByTestId("list");
    list.scrollTop = 240;
    view.rerender(<Tree action />);
    list.scrollTop = 0;   // display:none в браузере сбрасывает прокрутку
    view.rerender(<Tree action={false} />);
    expect(list.scrollTop).toBe(240);
  });
});

describe("PageWindow: размер", () => {
  it("size ставит вид окна в DOM, инлайн-ширины нет", () => {
    render(<PageWindow label="Таблица" close={() => {}} size="table">x</PageWindow>);
    const box = screen.getByRole("dialog", { name: "Таблица" });
    expect(box.getAttribute("data-size")).toBe("table");
    expect(box.getAttribute("style")).toBeNull();
  });

  it("старая width переводится в вид: ≤ 520 — S, ≤ 760 — M, до 1199 — L, от 1200 и любая строка — таблица, без неё — M", () => {
    const kinds = [[400, "s"], [520, "s"], [640, "m"], [760, "m"], [960, "l"], [1100, "l"], [1280, "table"], [2400, "table"], ["min(1760px, 100%)", "table"], ["max-content", "table"], [undefined, "m"]] as const;
    for (const [width, kind] of kinds) expect(sizeOfWidth(width)).toBe(kind);
    render(<PageWindow label="Старое" close={() => {}} width={2400}>x</PageWindow>);
    expect(screen.getByRole("dialog", { name: "Старое" }).getAttribute("data-size")).toBe("table");
  });
});

describe("PageWindow: ловушка Tab", () => {
  const open = () => render(<PageWindow label="Форма" close={() => {}}>
    <button>первая</button><input aria-label="поле" /><button disabled>выкл</button><button>последняя</button></PageWindow>);

  it("Tab с последнего элемента уходит на первый, Shift+Tab с первого — на последний", () => {
    open();
    screen.getByRole("button", { name: "последняя" }).focus();
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab" })).toBe(false);
    expect(screen.getByRole("button", { name: "первая" })).toHaveFocus();
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab", shiftKey: true })).toBe(false);
    expect(screen.getByRole("button", { name: "последняя" })).toHaveFocus();
  });

  it("Tab в середине списка не трогаем (браузер идёт сам); фокус за окном возвращается в окно", () => {
    open();
    screen.getByLabelText("поле").focus();
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab" })).toBe(true);
    const outside = document.createElement("button");
    document.body.appendChild(outside);
    outside.focus();
    fireEvent.keyDown(outside, { key: "Tab" });
    expect(screen.getByRole("button", { name: "первая" })).toHaveFocus();
    outside.remove();
  });

  it("слой над окном водит фокус сам: ловушка молчит, пока слой открыт, и работает после него", () => {
    open();
    const layer = document.createElement("div");
    layer.setAttribute("role", "menu");
    document.body.appendChild(layer);
    screen.getByRole("button", { name: "последняя" }).focus();
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab" })).toBe(true);
    layer.remove();
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab" })).toBe(false);
  });

  it("Esc игнорируется, пока открыт чужой слой, и закрывает окно после него", () => {
    const close = vi.fn();
    render(<PageWindow label="Форма" close={close}><button>внутри</button></PageWindow>);
    const layer = document.createElement("div");
    layer.setAttribute("role", "listbox");
    document.body.appendChild(layer);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    layer.remove();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("у нижнего окна ловушки нет: Tab ведёт верхнее", () => {
    render(<><PageWindow label="Нижнее" close={() => {}}><button>н1</button><button>н2</button></PageWindow>
      <PageWindow label="Верхнее" close={() => {}}><button>в1</button><button>в2</button></PageWindow></>);
    screen.getByRole("button", { name: "в2" }).focus();
    fireEvent.keyDown(document.activeElement as Element, { key: "Tab" });
    expect(screen.getByRole("button", { name: "в1" })).toHaveFocus();
  });
});

describe("PageWindow: ловушка Tab — лениво и по всем видам фокуса", () => {
  it("Tab в середине окна на 500 строк почти не считает стили и не перехватывается", () => {
    render(<PageWindow label="Набор" close={() => {}}>
      {Array.from({ length: 500 }, (_, index) => <div key={index}><button>строка {index}</button><button>ещё {index}</button></div>)}</PageWindow>);
    screen.getByRole("button", { name: "строка 250" }).focus();
    const styles = vi.spyOn(globalThis, "getComputedStyle");
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab" })).toBe(true);
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab", shiftKey: true })).toBe(true);
    expect(styles.mock.calls.length).toBeLessThanOrEqual(6);
    styles.mockRestore();
  });

  it("край окна на 500 строк: с последней кнопки на первую, с первой назад — на последнюю", () => {
    render(<PageWindow label="Набор" close={() => {}}>
      {Array.from({ length: 500 }, (_, index) => <button key={index}>к{index}</button>)}</PageWindow>);
    screen.getByRole("button", { name: "к499" }).focus();
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab" })).toBe(false);
    expect(screen.getByRole("button", { name: "к0" })).toHaveFocus();
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab", shiftKey: true })).toBe(false);
    expect(screen.getByRole("button", { name: "к499" })).toHaveFocus();
  });

  it("встроенный документ после последней кнопки — тоже элемент окна: с кнопки Tab идёт к нему, с него — по кругу", () => {
    render(<PageWindow label="Просмотр" close={() => {}}><button>первая</button><button>последняя</button><iframe title="Документ" /></PageWindow>);
    screen.getByRole("button", { name: "последняя" }).focus();
    expect(fireEvent.keyDown(document.activeElement as Element, { key: "Tab" })).toBe(true);
    const frame = screen.getByTitle("Документ");
    frame.focus();
    expect(fireEvent.keyDown(frame, { key: "Tab" })).toBe(false);
    expect(screen.getByRole("button", { name: "первая" })).toHaveFocus();
  });

  it("contenteditable, summary, audio и video с controls после кнопки — есть куда идти; tabindex=-1 и отключённое — нет", () => {
    const after = (node: ReactNode) => {
      const view = render(<PageWindow label="Разное" close={() => {}}><button>первая</button>{node}<button tabIndex={-1}>мимо</button><button disabled>выкл</button></PageWindow>);
      screen.getByRole("button", { name: "первая" }).focus();
      const free = fireEvent.keyDown(document.activeElement as Element, { key: "Tab" });
      view.unmount();
      return free;
    };
    expect(after(null)).toBe(false);  // дальше нет ничего — ловушка замыкает круг
    expect(after(<div contentEditable="true" />)).toBe(true);
    expect(after(<details><summary>больше</summary>x</details>)).toBe(true);
    expect(after(<audio controls />)).toBe(true);
    expect(after(<video controls />)).toBe(true);
    expect(after(<div contentEditable="false" />)).toBe(false);
  });
});

/** Клавиша через `gap` мс после прежней: время — её собственное, как у браузера; без него — человек, спустя две секунды. `false` — действие
 *  клавиши по умолчанию (нажать кнопку, уйти на следующую) отменено. */
let clock = 1_000_000;
function press(target: Element, key: string, gap = 2000) {
  clock += gap;
  const event = createEvent.keyDown(target, { key });
  Object.defineProperty(event, "timeStamp", { value: clock });
  return fireEvent(target, event);
}
/** Код и его конец (`tail`, обычно Enter) с этими паузами между клавишами, мс; `false` — действие конца отменено. */
function scan(target: () => Element, code: string, gap: number, enterAfter = gap, tail = ["Enter"]) {
  clock += 2000;
  for (const key of code) press(target(), key, gap);
  return tail.map((key, index) => press(target(), key, index ? gap : enterAfter)).some(Boolean);
}
const REFUSED = "Скан не принят — ответьте на вопрос и отсканируйте ещё раз.";

describe("PageWindow confirm: скан — не ответ на вопрос", () => {
  it("страница была занята между кодом и Enter: время — самой клавиши, и Enter сканера остаётся его концом", () => {
    render(<PageWindow label="Удалить столбец" size="confirm" close={vi.fn()}><button type="button">Удалить</button></PageWindow>);
    const key = screen.getByRole("button", { name: "Удалить" });
    clock += 2000;
    for (const letter of "PPM.26.000009") press(key, letter, 8);
    const late = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 5000);   // обработчик дошёл до Enter через пять секунд
    expect(press(key, "Enter", 8)).toBe(false);
    late.mockRestore();
  });

  const question = (close: () => void, size: "confirm" | "s" = "confirm", field = false) => <PageWindow label="Удалить столбец" size={size} close={close} initialFocus="[data-cancel]">
    <button type="button" data-cancel="">Отмена</button><button type="button">Удалить</button>{field && <input aria-label="Причина" />}
  </PageWindow>;
  const button = (name: string) => () => screen.getByRole("button", { name });

  it.each([["«Отмена» в фокусе", button("Отмена")], ["кнопка действия в фокусе", button("Удалить")], ["фокус вне кнопок", () => document.body]])("%s: ничего не нажато, вопрос говорит «скан не принят»", (_name, target) => {
    const close = vi.fn();
    render(question(close));
    expect(scan(target, "PPM.26.000009", 8)).toBe(false);
    expect(screen.getByRole("alert")).toHaveTextContent(REFUSED);
    expect(close).not.toHaveBeenCalled();
    expect(scan(target, "ЗЗЬю26ю000010", 30, 400)).toBe(false);  // русская раскладка, Enter радиосканера отстал
  });

  it("человек отвечает как всегда: Enter и пробел без набора, буква и Enter спустя паузу, Tab, Esc", () => {
    const close = vi.fn();
    render(question(close));
    const cancel = button("Отмена");
    for (const key of ["Enter", " ", "Tab"]) expect(press(cancel(), key)).toBe(true);
    expect(scan(cancel, "а", 200, 1200)).toBe(true);
    expect(screen.queryByRole("alert")).toBeNull();
    scan(cancel, "PPM.26.000009", 8);
    expect(press(cancel(), "Enter", 150)).toBe(true);  // и сразу после непринятого скана
    fireEvent.keyDown(cancel(), { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it.each([["Tab", ["Tab"]], ["пробел", [" "]], ["Tab и Enter", ["Tab", "Enter"]], ["пробел и Enter", [" ", "Enter"]], ["Enter дважды", ["Enter", "Enter"]]])("конец скана — %s: отклонён так же, со словами; после него клавиши снова человека", (_name, tail) => {
    render(question(vi.fn()));
    const cancel = button("Отмена");
    expect(scan(cancel, "PPM.26.000009", 8, 8, tail)).toBe(false);
    expect(screen.getAllByRole("alert").map((alert) => alert.textContent)).toEqual([REFUSED]);
    for (const key of ["Enter", " ", "Tab"]) expect(press(cancel(), key, 150)).toBe(true);
  });

  it.each([["Enter"], [" "], ["Tab"]])("случайная буква и «%s» в ту же секунду: отклонено один раз и со словами, второе нажатие отвечает", (key) => {
    render(question(vi.fn()));
    const cancel = button("Отмена");
    expect(scan(cancel, "а", 300, 300, [key])).toBe(false);
    expect(screen.getByRole("alert")).toHaveTextContent(REFUSED);
    expect(press(cancel(), key, 150)).toBe(true);
  });

  it("скан не попадает в поле под вопросом, а его Enter — к слушателям страницы; палитра над вопросом печатает", () => {
    const page = vi.fn((event: KeyboardEvent) => event.key);
    window.addEventListener("keydown", page); document.addEventListener("keydown", page, true);
    render(<><input aria-label="Поле страницы" /><div className="palette" role="dialog" aria-label="Поиск"><input aria-label="Поиск по ERP" /></div>{question(vi.fn())}</>);
    const under = () => screen.getByLabelText("Поле страницы");
    expect(fireEvent.keyDown(under(), { key: "P" })).toBe(false);  // буква в поле не печатается
    expect(scan(under, "PPM.26.000009", 8)).toBe(false);
    expect(scan(button("Отмена"), "PPM.26.000009", 8, 8, ["Tab", "Enter"])).toBe(false);
    expect(page.mock.results.map((result) => result.value)).not.toContain("Enter");
    expect(page.mock.results.map((result) => result.value)).not.toContain("Tab");
    expect(scan(() => screen.getByLabelText("Поиск по ERP"), "провод", 80)).toBe(true);
    window.removeEventListener("keydown", page); document.removeEventListener("keydown", page, true);
  });

  it("вопрос закрыт — его слушатель снят: скан снова идёт странице", () => {
    const added = vi.spyOn(window, "addEventListener"); const removed = vi.spyOn(window, "removeEventListener");
    const keys = (calls: unknown[][]) => calls.filter(([type]) => type === "keydown").map(([, listener]) => listener);
    const view = render(<><input aria-label="Поле страницы" />{question(vi.fn())}</>);
    const under = () => screen.getByLabelText("Поле страницы");
    expect(scan(under, "PPM.26.000009", 8)).toBe(false);
    view.rerender(<><input aria-label="Поле страницы" /></>);
    expect(scan(under, "PPM.26.000009", 8)).toBe(true);
    expect(keys(added.mock.calls)).toHaveLength(1);
    expect(keys(removed.mock.calls)).toEqual(keys(added.mock.calls));
    added.mockRestore(); removed.mockRestore();
  });

  it("поле внутри вопроса печатает, обычное окно сканы не трогает, вопрос под другим окном — тоже", () => {
    const view = render(question(vi.fn(), "confirm", true));
    const field = () => screen.getByLabelText("Причина");
    expect(fireEvent.keyDown(field(), { key: "б" })).toBe(true);
    expect(scan(field, "брак", 60)).toBe(true);
    press(document.body, "а");
    press(field(), "б", 100);
    expect(press(button("Отмена")(), "Enter", 100)).toBe(true);   // набирали уже в поле: Enter на кнопке — ответ
    expect(screen.queryByRole("alert")).toBeNull();
    view.unmount();
    const plain = render(question(vi.fn(), "s"));
    expect(scan(button("Отмена"), "PPM.26.000009", 8)).toBe(true);
    plain.unmount();
    render(<>{question(vi.fn())}<PageWindow label="Верхнее" close={vi.fn()}><button type="button">Сканируйте</button></PageWindow></>);
    expect(scan(button("Сканируйте"), "PPM.26.000009", 8)).toBe(true);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("PageWindow scanRefusal: рабочее окно, где клавиши нажимают только рукой", () => {
  const SAID = "Скан не принят: закройте это окно и отсканируйте ещё раз.";
  const work = (close: () => void) => <PageWindow label="Проверки ВАЦ" size="table" close={close} scanRefusal={SAID}>
    <button type="button">Измерить</button><input aria-label="Причина" /></PageWindow>;
  const key = () => screen.getByRole("button", { name: "Измерить" });

  it("скан с фокусом на клавише её не нажимает, окно говорит своими словами; щелчок их снимает, следующий скан — снова", () => {
    const close = vi.fn();
    render(work(close));
    expect(press(key(), "Enter")).toBe(true);  // человек
    for (const tail of [["Enter"], [" ", "Enter"], ["Tab", "Enter"]]) {
      expect(scan(key, "PPM.26.000009", 8, 8, tail)).toBe(false);
      expect(screen.getByRole("alert")).toHaveTextContent(SAID);
      fireEvent.pointerDown(key());
      expect(screen.queryByRole("alert")).toBeNull();
    }
    expect(press(key(), "Enter")).toBe(true);
    expect(close).not.toHaveBeenCalled();
  });

  it("место под полосу «Скан не принят» на телефоне отмечено у вопроса и у окна с `scanRefusal`, у остальных его нет", () => {
    const { rerender } = render(work(vi.fn()));
    expect(screen.getByRole("dialog")).toHaveAttribute("data-scan-strip");
    rerender(<PageWindow label="Вопрос" size="confirm" close={vi.fn()}>Удалить?</PageWindow>);
    expect(screen.getByRole("dialog")).toHaveAttribute("data-scan-strip");
    rerender(<PageWindow label="Форма" size="m" close={vi.fn()}>Поля</PageWindow>);
    expect(screen.getByRole("dialog")).not.toHaveAttribute("data-scan-strip");
  });

  it("поле окна печатает как всегда, Esc закрывает; без `scanRefusal` окно сканы не трогает", () => {
    const close = vi.fn();
    const view = render(work(close));
    expect(scan(() => screen.getByLabelText("Причина"), "грязь", 90)).toBe(true);
    fireEvent.keyDown(key(), { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
    view.unmount();
    render(<PageWindow label="Обычное" size="table" close={vi.fn()}><button type="button">Измерить</button></PageWindow>);
    expect(scan(key, "PPM.26.000009", 8)).toBe(true);
  });
});

describe("PageWindow dirty: «Закрыть без сохранения?»", () => {
  const form = (close: () => void, dirty?: boolean) => <PageWindow label="Поставка" close={close} dirty={dirty} dismissable>
    <button type="button" className="td-x" aria-label="Закрыть окно" onClick={close}>×</button>
    <button type="button" data-window-close="" onClick={close}>Отмена</button>
    <button type="button">Провести</button>
    <input aria-label="Факт" />
  </PageWindow>;
  const overlay = () => screen.getByRole("dialog", { name: "Поставка" }).parentElement!;
  const question = () => screen.queryByRole("dialog", { name: "Закрыть без сохранения?" });
  const ways: Array<[string, () => void]> = [
    ["Esc в поле", () => fireEvent.keyDown(screen.getByLabelText("Факт"), { key: "Escape" })],
    ["Esc с <body>", () => { (document.activeElement as HTMLElement | null)?.blur(); fireEvent.keyDown(document.body, { key: "Escape" }); }],
    ["×", () => fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }))],
    ["«Отмена» с data-window-close", () => fireEvent.click(screen.getByRole("button", { name: "Отмена" }))],
    ["щелчок мимо окна", () => fireEvent.mouseDown(overlay())],
  ];

  it.each(ways)("%s: спрашивает, «Остаться» оставляет окно, согласие закрывает один раз", (_name, leave) => {
    const close = vi.fn();
    render(form(close, true));
    leave();
    expect(close).not.toHaveBeenCalled();
    expect(question()).toHaveTextContent("Введённое пропадёт.");
    expect(screen.getByRole("button", { name: "Остаться" })).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "Остаться" }));
    expect(question()).toBeNull();
    expect(close).not.toHaveBeenCalled();
    leave();
    fireEvent.click(screen.getByRole("button", { name: "Закрыть без сохранения" }));
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("скан, пока открыт вопрос: «Остаться» не нажата, окно и вопрос стоят, сказано почему; новый вопрос — без прежних слов", () => {
    const close = vi.fn();
    render(form(close, true));
    const leave = () => fireEvent.keyDown(screen.getByLabelText("Факт"), { key: "Escape" });
    leave();
    expect(scan(() => screen.getByRole("button", { name: "Остаться" }), "PPM.26.000009", 8)).toBe(false);
    expect(screen.getAllByRole("alert").map((alert) => alert.textContent)).toEqual([REFUSED]);  // одна защита — одно сообщение
    expect(close).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Остаться" }));
    leave();
    expect(question()).not.toHaveTextContent("Скан не принят");
  });

  it.each(ways)("%s без dirty закрывает сразу, как раньше", (_name, leave) => {
    const close = vi.fn();
    render(form(close));
    leave();
    expect(question()).toBeNull();
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("щелчок мимо окна не уводит фокус с «Остаться»; без dirty щелчок прежний", () => {
    const view = render(form(vi.fn(), true));
    expect(fireEvent.mouseDown(overlay())).toBe(false); // preventDefault: браузер не переносит фокус
    view.unmount();
    render(form(vi.fn()));
    expect(fireEvent.mouseDown(overlay())).toBe(true);
  });

  it("Esc на вопросе — остаться; набранное и другие кнопки целы", () => {
    const close = vi.fn();
    render(form(close, true));
    fireEvent.change(screen.getByLabelText("Факт"), { target: { value: "40" } });
    fireEvent.click(screen.getByRole("button", { name: "Провести" }));
    expect(question()).toBeNull();
    fireEvent.keyDown(screen.getByLabelText("Факт"), { key: "Escape" });
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(question()).toBeNull();
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Факт")).toHaveValue("40");
  });

  it("× окна, открытого из этого, спрашивает только своё окно", () => {
    const lower = vi.fn(); const upper = vi.fn();
    render(<PageWindow label="Нижнее" close={lower} dirty><PageWindow label="Верхнее" close={upper}>
      <button type="button" className="td-x" aria-label="Закрыть верхнее" onClick={upper}>×</button></PageWindow></PageWindow>);
    fireEvent.click(screen.getByRole("button", { name: "Закрыть верхнее" }));
    expect(upper).toHaveBeenCalledTimes(1);
    expect(question()).toBeNull();
  });
});
