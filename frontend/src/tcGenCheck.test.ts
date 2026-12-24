import { describe, expect, it } from "vitest";
import { ETK_WORDING_KEY, FORM_WARNINGS_KEY, withEtkWording, acceptedEntries, acceptedFromDocument, blockingCount, checkId, collectChecks, issueStopText, kitArt, openCount, openDocumentWarnings, opWithoutCardWarning, splitFormWarnings } from "./tcGenCheck";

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

  it("две строки базы на один артикул: оба написания — как в базе, «Открыть строки…» ведёт к ним", () => {
    const contact = "В БД.ТЕР несколько строк с артикулом «РПИ-М 2,5 (4,8)»: «РПИ-М 2,5 (4,8)», «РПИ-М 2.5 (4.8)» — длина зачистки и L+/L− не взяты ни из одной. Оставьте одну действующую строку, лишнюю уберите в архив и обновите страницу.";
    const lug = "Свободные концы «НВ4 0,2 красный»: в справочнике несколько строк: «НВИ 2,5-4», «НВИ 2.5-4» — опрессовки не будет.";
    const items = collectChecks({ warnings: [contact, lug] });
    expect(items.map((item) => [item.title, item.text, item.target, item.fixLabel, item.stored])).toEqual([
      ["Две строки базы на один артикул", contact, { kind: "terminal", art: "РПИ-М 2,5 (4,8)" }, "Открыть строки…", contact],
      ["Две строки базы на один артикул", lug, { kind: "terminal", art: "НВИ 2,5-4" }, "Открыть строки…", lug]]);
  });

  it("припуск, который строки базы на разные сечения дают разный: «Открыть строки…» ведёт к артикулу, числа — как в базе", () => {
    const text = "L+ у А1 не взят: в БД.ТЕР несколько строк «X-1.5» (30–26 AWG — 2.5; 24–22 AWG — 5), и какая из них для провода «UL1007 20 AWG», по сечению не определить — длина реза без этого припуска. Поправьте сечения строк в базе, лишнюю уберите в архив и обновите страницу.";
    expect(collectChecks({ warnings: [text] })).toEqual([{ id: text, level: "warn", title: "Припуск по сечению не выбрать", text, where: "в «Базе данных»", target: { kind: "terminal", art: "X-1.5" }, fixLabel: "Открыть строки…", stored: text }]);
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

  it("«осталось N»: блокирующие и непринятые", () => {
    const items = collectChecks({ serverError: "Выберите шаблон", unusedKit: ["A × 1 — контакт", "B × 2 — провод"] });
    expect(blockingCount(items)).toBe(1);
    expect(openCount(items, {})).toBe(3);
    const accepted = { [items[1].id]: "выдаёт склад", "старая строка": "больше нет" };
    expect(openCount(items, accepted)).toBe(2);
    expect(kitArt("SXH-001T-P0.6 × 8 — контакт")).toBe("SXH-001T-P0.6");
  });

  it("«Нет нормы обжима»: в ЭТК — «нет в карте», как она печатает, и «Открыть терминал…» в строке", () => {
    const [item] = collectChecks({ preview: { warnings: ["Операция 2 (PRS_TERM): нет нормы терминала SXH-001T-P0.6 для 0,5 мм² (20 AWG)"], operations: [], hasRoute: true } });
    expect(item.text).toContain("высота обжима будет «нет в карте»");
    expect(item.text).not.toContain("нет в базе");
    expect(item).toMatchObject({ target: { kind: "terminal", art: "SXH-001T-P0.6" }, fixLabel: "Открыть терминал…" });
  });

  it("«Норма обжима расчётная» (владелец 10.12.2026): текст сервера как есть, без «нет в карте», принимается по своему ключу", () => {
    const text = "Операция 2 (CUT_WIRE+1crimp): норма терминала SYM-001T-P0.6 для 0,5 мм² (20 AWG) расчётная, вне диапазона производителя — высота обжима от 22 AWG +10 %, отрыв по сечению, как у других контактов JST; подтвердить на пробных образцах";
    const [item] = collectChecks({ opLabels: ["Резка", "Резка и опрессовка"], preview: { warnings: [text], operations: [], hasRoute: true } });
    expect(item.title).toBe("Норма обжима расчётная");
    expect(item.text).toBe("Операция 2 «Резка и опрессовка»: норма терминала SYM-001T-P0.6 для 0,5 мм² (20 AWG) расчётная, вне диапазона производителя — высота обжима от 22 AWG +10 %, отрыв по сечению, как у других контактов JST; подтвердить на пробных образцах.");
    expect(item.text).not.toContain("нет в карте");
    expect(item).toMatchObject({ id: checkId(text), level: "warn", target: { kind: "terminal", art: "SYM-001T-P0.6" } });
  });

  it("принятое уходит на сервер с ключами его предупреждений: состав вне операций — когда приняты все строки", () => {
    const kit = "Состав КБ не вошёл ни в одну операцию: A × 1 — контакт; B × 2 — провод";
    const items = collectChecks({ unusedKit: ["A × 1 — контакт", "B × 2 — провод"], pinout: [{ id: "ep1", key: "А1", conn: "" }],
      preview: { warnings: [kit], operations: [], hasRoute: true } });
    const pinout = items.find((item) => item.title === "Распиновка не проверена")!;
    const [first, second] = items.filter((item) => item.title === "Состав не вошёл в операции");
    const partly = acceptedEntries({ [first.id]: "склад", [pinout.id]: "прямая" }, items, [kit]);
    expect(partly.map((entry) => entry.key)).toEqual([first.id, pinout.id]);
    expect(partly[1]).toEqual({ key: pinout.id, text: `Распиновка не проверена. ${pinout.text}`, reason: "прямая" });
    const all = acceptedEntries({ [first.id]: "склад", [second.id]: "склад" }, items, [kit]);
    expect(all.at(-1)).toEqual({ key: kit, text: kit, reason: "склад" });
  });

  it("принятое в ЭТК открывается в «Проверке» с тем, кто и когда принял", () => {
    const { accepted, stamps } = acceptedFromDocument({ accepted_warnings: [
      { key: "Нет схемы ПФ", text: "Нет схемы ПФ", reason: "одна операция", by: "Анна", at: "2026-12-10T14:30" }, { key: "", reason: "x" },
    ] });
    expect(accepted).toEqual({ "Нет схемы ПФ": "одна операция" });
    expect(stamps["Нет схемы ПФ"]).toMatchObject({ by: "Анна", at: "2026-12-10T14:30" });
  });

  it("принятое по исчезнувшему предупреждению не уходит на сервер", () => {
    const norm = "Операция 2 (PRS_TERMINAL_auto): нет нормы терминала SXH-001T-P0.6 для провода 0.5";
    const accepted = { [norm]: "норма будет позже", "Распиновка не проверена: А1": "прямая" };
    // Норму добавили, распиновку проверили: строк нет — принятое по ним не отправляется.
    expect(acceptedEntries(accepted, [], [])).toEqual([]);
    // Предупреждение сервера снова есть: уходит; строка экрана есть — уходит.
    const items = collectChecks({ pinout: [{ id: "ep1", key: "А1", conn: "" }] });
    expect(acceptedEntries(accepted, items, [norm]).map((entry) => entry.key).sort()).toEqual([norm, "Распиновка не проверена: А1"].sort());
  });

  it("непринятые предупреждения записанной ЭТК — по тому же правилу, что у сервера", () => {
    const open = openDocumentWarnings({
      warnings: ["Операция 1 (Резка): не задана норма времени", "Нет нормы  X", "Нет нормы X"],
      accepted_warnings: [{ key: "Нет нормы X", reason: "так", by: "Анна", at: "" }],
    });
    expect(open.map((item) => [item.id, item.title])).toEqual([["Операция 1 (Резка): не задана норма времени", "Нет нормы времени"]]);
    expect(openDocumentWarnings(null)).toEqual([]);
    const named = openDocumentWarnings({ operations: [{ title: "CUT_WIRE_auto | Резка" }, { title: "PRS_TERMINAL_auto | Опрессовка терминалов (А)" }],
      warnings: ["Операция 2 (PRS_TERMINAL_auto): нет нормы терминала XHP-T для 0,5 мм²"] });
    expect(named[0].text).toMatch(/^Операция 2 «Опрессовка терминалов \(А\)»/);
  });
});

describe("G4: a warning acceptance does not remove", () => {
  const BRAIDS = "Операция 7 (SDR_DB): способ присоединения оплёток экранов к контактам 1, 20 не задан — выберите его по чертежу; ЭТК не выпускается, пока способ не задан (принятием не снимается)";
  it("is shown without «Принять как есть», stays open when accepted and is never sent accepted", async () => {
    const { acceptedEntries, collectChecks, openCount, openDocumentWarnings } = await import("./tcGenCheck");
    const items = collectChecks({ preview: { warnings: [BRAIDS], operations: [], hasRoute: true } });
    const item = items.find((one) => one.noAccept)!;
    expect(item.title).toBe("Способ присоединения оплёток не задан");
    expect(item.text).not.toContain("принятием не снимается");
    expect(openCount(items, { [item.id]: "так надо" })).toBe(1);
    expect(acceptedEntries({ [item.id]: "так надо" }, items, [BRAIDS])).toEqual([]);
    const document = { warnings: [BRAIDS], accepted_warnings: [{ key: BRAIDS, text: BRAIDS, reason: "так надо" }] };
    expect(openDocumentWarnings(document).map((one) => one.noAccept)).toEqual([true]);
  });
});

describe("L07 (обход 21.12): проверки экрана генератора записываются в ЭТК", () => {
  const WIRE = "• «Провод НВ4 0,5 мм²» (0.5 мм²) вне диапазона терминала A «Клемма JST SXH-001T-P0.6» (0.08–0.35 мм²)";
  const items = collectChecks({ warnings: [WIRE], opsWithoutCard: [{ label: "Пайка разъёма А1 — XHP-4", number: 2 }] });
  const wire = items.find((item) => item.title === "Провод не подходит к контакту")!;
  const noCard = items.find((item) => item.title === "Операция без карточки")!;

  it("операция без карточки принятием не снимается; обе проверки знают свой текст в ЭТК", () => {
    expect(noCard).toMatchObject({ level: "warn", noAccept: true, stored: checkId(opWithoutCardWarning("Пайка разъёма А1 — XHP-4")) });
    expect(noCard.text).toBe("2 «Пайка разъёма А1 — XHP-4» не войдёт в ЭТК — заведите карточку операции. Принять как есть нельзя.");
    expect(wire.stored).toBe(checkId(WIRE));
    // Принять нельзя: даже с причиной она остаётся открытой.
    expect(openCount(items, { [noCard.id]: "так надо", [wire.id]: "по КД" })).toBe(1);
  });

  it("сборка получает их отдельно от принятого: в конфиге `formWarnings`, принятое — с причиной", () => {
    const entries = acceptedEntries({ [wire.id]: "по КД", [noCard.id]: "так надо" }, items, []);
    expect(entries.filter((entry) => !entry.form)).toEqual([{ key: wire.id, text: `${wire.title}. ${wire.text}`, reason: "по КД" }]);
    expect(entries.filter((entry) => entry.form).map((entry) => [entry.key, entry.reason])).toEqual([[noCard.stored, ""], [wire.stored, ""]]);
    const sent = splitFormWarnings({ ops: [] }, entries);
    expect(sent.config).toEqual({ ops: [], [FORM_WARNINGS_KEY]: [noCard.stored, wire.stored] });
    expect(sent.accepted).toEqual([{ key: wire.id, text: `${wire.title}. ${wire.text}`, reason: "по КД" }]);
    // Нечего нести — ключа нет вовсе (не пустой список): конфиг как до L07.
    expect(splitFormWarnings({ ops: [] }, []).config).toEqual({ ops: [] });
    expect(splitFormWarnings({ ops: [] }, undefined)).toEqual({ config: { ops: [] } });
    // Редакция слов листа — у каждой сборки из генератора (у прежних карт её нет — их слова не меняются).
    expect(withEtkWording({ ops: [] })).toEqual({ ops: [], [ETK_WORDING_KEY]: 1 });
  });

  it("в предпросмотре сервер возвращает их же — второй строкой в «Проверке» они не встают", () => {
    const again = collectChecks({ warnings: [WIRE], opsWithoutCard: [{ label: "Пайка разъёма А1 — XHP-4", number: 2 }],
      preview: { warnings: [WIRE, opWithoutCardWarning("Пайка разъёма А1 — XHP-4")], operations: [], hasRoute: true } });
    expect(again.map((item) => item.title)).toEqual(["Операция без карточки", "Провод не подходит к контакту"]);
  });

  it("лист ЭТК видит их так же, как «Проверка»: провод — с заголовком, операция без карточки закрывает выпуск", () => {
    const document = { warnings: [WIRE, opWithoutCardWarning("Пайка разъёма А1 — XHP-4")], operations: [] };
    const open = openDocumentWarnings(document);
    expect(open.map((item) => [item.title, Boolean(item.noAccept)])).toEqual([["Провод не подходит к контакту", false], ["Операция без карточки", true]]);
    expect(issueStopText(open)).toBe("Выпуск закрыт: «Пайка разъёма А1 — XHP-4» не войдёт в ЭТК — заведите карточку операции");
    expect(issueStopText(open.slice(0, 1))).toBe("");
  });

  it("«нет карточки» сервера новой редакции принятием не снимается и закрывает выпуск; прежняя — как была", () => {
    const hard = "Операция 4 (prsTerm): нет карточки PRS_TERM — заведите карточку операции (принятием не снимается)";
    const [item] = openDocumentWarnings({ warnings: [hard], operations: [], accepted_warnings: [{ key: hard, reason: "так" }] });
    expect(item).toMatchObject({ title: "Нет карточки операции", noAccept: true });
    expect(item.text).toBe("Операция 4 «prsTerm»: нет карточки PRS_TERM — заведите карточку операции. Принять как есть нельзя.");
    expect(issueStopText([item])).toBe("Выпуск закрыт: Операция 4 «prsTerm»: нет карточки PRS_TERM — заведите карточку операции");
    const soft = openDocumentWarnings({ warnings: ["Операция 4 (prsTerm): нет карточки PRS_TERM"], operations: [] })[0];
    expect(soft).toMatchObject({ title: "Нет карточки операции" });
    expect(soft.noAccept).toBeUndefined();
  });
});
