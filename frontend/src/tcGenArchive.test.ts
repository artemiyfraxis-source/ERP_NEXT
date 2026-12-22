import { expect, it } from "vitest";
import { makeGen, type GenData, type GenState } from "./tcGenLogic";
import { DSA, fullHarness } from "./tcGenRealHarness.fixture";

/*
 * «В архив» записи «Базы данных» (L15b): генератор читает архивные записи, чтобы то, что их уже называет, находилось как
 * раньше, но в выбор для новой работы их не даёт. Выбор из баз у генератора — трубки (БД.МАТ: «Добавить трубку», трубка под
 * маркировку проводов, прозрачная трубка поверх метки) и типы наконечников хвостов. Терминалы, разъёмы и кабели генератор
 * берёт только по артикулу из состава — их «выбора» нет, архивная находится после действующей (TcGeneratorRefBases.test).
 */
const lug = (article: string, archived = false) => ({
  id: article, article, articleBag: "", type: article.split(" ")[0], ...(archived ? { archived: true } : {}),
}) as unknown as NonNullable<GenData["lugRecords"]>[number];

it("an archived tube is offered neither to «Добавить трубку» nor under the wire marks nor over a mark", () => {
  const data: GenData = { ...DSA, markMats: [
    { name: "ТТК 16/4мм, черная", group: "ТТК", unit: "м" },
    { name: "ТТК 20/5мм, черная", group: "ТТК", unit: "м", archived: true },
    { name: "Трубка ТМ 2,5 белая", group: "ТУТ", unit: "м", archived: true },
  ] };
  const S: GenState = { ...fullHarness(), hs: { ...fullHarness().hs, rows: [] } };
  const gen = makeGen(data, S);
  expect(gen.hsTubeOptions_().ref.map((m) => m.name)).toEqual(["ТТК 16/4мм, черная"]);
  expect(gen.wireMarkTubeOptions_()).not.toContain("ТТК 20/5мм, черная");
  expect(gen.wireMarkTubeOptions_()).not.toContain("Трубка ТМ 2,5 белая");
});

it("an archived lug gives no lug type to choose", () => {
  const data: GenData = { ...DSA, lugRecords: [lug("НШВИ 0.5-8"), lug("НКИ 1.5-4", true)] };
  const gen = makeGen(data, fullHarness());
  expect(gen.lugTypes_()).toEqual(["НШВИ"]);
});
