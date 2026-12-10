import { describe, expect, it } from "vitest";
import { acceptedNow, blockingCount, collectChecks, kitArt, openCount } from "./tcGenCheck";

describe("шаг «Проверка» генератора (RD9)", () => {
  it("блокирующее сверху, предупреждения — с полем, куда вести «Исправить…»", () => {
    const items = collectChecks({
      numbers: [{ label: "Длина по чертежу", error: "«150,5,» — не число" }],
      formError: { text: "Поле «Длина по чертежу»: «150,5,» — не число.", field: "Длина по чертежу" },
      warnings: ["• «Провод НВ4 0,5 мм²» (0.5 мм²) вне диапазона терминала A «Клемма JST SXH-001T-P0.6» (0.08–0.35 мм²)"],
      pinout: [{ id: "ep1", key: "А1", conn: "XHP-4" }, { id: "ep2", key: "В1", conn: "XHP-4" }],
      unusedKit: ["SXH-001T-P0.6 × 8 — контакт"], canRemoveKit: true,
    });
    // Число не дублируется ошибкой формы.
    expect(items.filter((item) => item.level === "block")).toHaveLength(1);
    expect(items[0]).toMatchObject({ level: "block", title: "Неверное число", target: { kind: "field", label: "Длина по чертежу" } });
    const terminal = items.find((item) => item.title === "Провод не подходит к контакту")!;
    expect(terminal.target).toEqual({ kind: "field", label: "Терминал А1" });
    // Десятичная запятая и сторона по-русски.
    expect(terminal.text).toBe("«Провод НВ4 0,5 мм²» (0,5 мм²) вне диапазона терминала А «Клемма JST SXH-001T-P0.6» (0,08–0,35 мм²)");
    expect(items.find((item) => item.title === "Распиновка не проверена")).toMatchObject({ target: { kind: "pinout", id: "ep1" }, fixLabel: "Проверить распиновку" });
    expect(items.find((item) => item.title === "Состав не вошёл в операции")).toMatchObject({ target: { kind: "kitRemove", art: "SXH-001T-P0.6" } });
  });

  it("предупреждения собранной сервером ЭТК: норма времени ведёт к полю операции, КВТ по умолчанию сказано прямо", () => {
    const items = collectChecks({
      opLabels: ["Резка — НВ4 0,5", "Опрессовка терминалов А1"],
      preview: {
        warnings: ["Операция 2 (Опрессовка терминалов А1): не задана норма времени", "Состав КБ не вошёл ни в одну операцию: SXH × 8", "Операция 5 (Пайка): не заполнен ход операции"],
        operations: [{ position: 3, label: "Усадка трубки", card: { steps: [{ text: "Режим 90…120 °C — производитель по умолчанию — КВТ ТУТнг-LS 2:1" }] } }],
        hasRoute: false,
      },
    });
    expect(items.map((item) => item.title)).toEqual(["Нет нормы времени", "Пустой ход операции", "Термоусадка без производителя — взята КВТ", "Нет схемы ПФ"]);
    expect(items[0].target).toEqual({ kind: "time", label: "Опрессовка терминалов А1" });
    expect(items[1].where).toContain("Шаблонах техкарт");
    expect(items[2].text).toContain("ТУТнг-LS 2:1");
    expect(items[2].text).toContain("3 «Усадка трубки»");
  });

  it("код карточки в предупреждении сервера заменяется названием операции из «Итога»", () => {
    const [item] = collectChecks({ opLabels: ["Резка", "Опрессовка терминалов А1"],
      preview: { warnings: ["Операция 2 (PRS_TERMINAL_auto): нет нормы терминала SXH-001T-P0.6 для 0,5 мм² (20 AWG)"], operations: [], hasRoute: true } });
    expect(item.title).toBe("Нет нормы обжима");
    expect(item.text).toContain("Операция 2 «Опрессовка терминалов А1»");
    expect(item.text).not.toContain("PRS_TERMINAL_auto");
  });

  it("конфликт версий — блокирующая строка с «Открыть свежую ЭТК»", () => {
    const text = "ЭТК 713К.4 КБ1 изменилась после того, как вы открыли форму: сейчас черновик от 10.12.2026 13:30. Ваши правки не сохранены — перенесите их в свежую ЭТК.";
    const [item] = collectChecks({ conflict: text });
    expect(item).toMatchObject({ level: "block", target: { kind: "reload" }, fixLabel: "Открыть свежую ЭТК" });
  });

  it("«осталось N»: блокирующие и непринятые; принятое берётся в сборку только по нынешним строкам", () => {
    const items = collectChecks({ serverError: "Выберите шаблон", unusedKit: ["A × 1 — контакт", "B × 2 — провод"] });
    expect(blockingCount(items)).toBe(1);
    expect(openCount(items, {})).toBe(3);
    const accepted = { [items[1].id]: "выдаёт склад", "старая строка": "больше нет" };
    expect(openCount(items, accepted)).toBe(2);
    expect(acceptedNow(items, accepted)).toEqual({ [items[1].id]: "выдаёт склад" });
    expect(kitArt("SXH-001T-P0.6 × 8 — контакт")).toBe("SXH-001T-P0.6");
  });
});
