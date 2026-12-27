import { expect, it } from "vitest";
import type { ReferenceMaps, ReferencePair } from "./api";
import { halfFilledWords, mapChanges, mergeMaps, savedMapsOf } from "./referenceMaps";

const pair = (key: string, value: string): ReferencePair => ({ key, value });
const maps = (...suppliers: ReferencePair[]): ReferenceMaps => ({ suppliers, countries: [], gost_awg: [] });

it("two people: the rows added by either stay, a row only one of them changed takes that change", () => {
  const base = maps(pair("a.ru", "А"), pair("b.ru", "Б"), pair("c.ru", "В"), pair("d.ru", "Г"));
  const mine = maps(pair("a.ru", "А1"), pair("b.ru", "Б"), pair("d.ru", "Г"), pair("мой.рф", "Мой")); // a edited, c removed, one added
  const fresh = maps(pair("a.ru", "А"), pair("b.ru", "ББ"), pair("c.ru", "В"), pair("чужой.рф", "Чужой")); // b edited, d removed, one added
  const { maps: result, clashes } = mergeMaps(base, mine, fresh);
  expect(result.suppliers).toEqual([pair("a.ru", "А1"), pair("b.ru", "ББ"), pair("чужой.рф", "Чужой"), pair("мой.рф", "Мой")]);
  expect(clashes).toEqual([]);
});

it("a row both changed keeps the edit made here and names the other value; the same edit is no clash", () => {
  const base = maps(pair("a.ru", "А"), pair("b.ru", "Б"), pair("c.ru", "В"), pair("d.ru", "Г"));
  const { maps: result, clashes } = mergeMaps(base, maps(pair("a.ru", "мой"), pair("b.ru", "одно"), pair("d.ru", "Г1")),
    maps(pair("https://www.a.ru/", "чужой"), pair("b.ru", "одно"), pair("c.ru", "В1")));
  expect(result.suppliers).toEqual([pair("a.ru", "мой"), pair("b.ru", "одно"), pair("d.ru", "Г1")]);
  expect(clashes).toEqual([
    { tab: "suppliers", key: "a.ru", theirs: "чужой", mine: "мой" }, { tab: "suppliers", key: "c.ru", theirs: "В1", mine: null },
    { tab: "suppliers", key: "d.ru", theirs: null, mine: "Г1" }]);
});

it("a row not filled in yet and a key typed twice are not dropped by the merge", () => {
  const { maps: result } = mergeMaps(maps(pair("a.ru", "А")), maps(pair("a.ru", "А"), pair("a.ru", "второй"), pair("", ""), pair("", "без домена")), maps(pair("a.ru", "А")));
  expect(result.suppliers).toEqual([pair("a.ru", "второй"), pair("", ""), pair("", "без домена"), pair("a.ru", "А")]);
});

it("the edits are counted by their rows, not by their places: a removed first row is one edit", () => {
  const base = maps(pair("a.ru", "А"), pair("b.ru", "Б"), pair("c.ru", "В"));
  expect(mapChanges(base, maps(pair("b.ru", "Б"), pair("c.ru", "В")))).toBe(1);
  expect(mapChanges(base, maps(pair("a2.ru", "А"), pair("b.ru", "Б1"), pair("c.ru", "В"), pair("", "")))).toBe(3);
  expect(mapChanges(base, base)).toBe(0);
  expect(savedMapsOf("not json")).toEqual(maps());
});

it("half-filled rows are named by their table and what is missing", () => {
  expect(halfFilledWords({ ...maps(pair("nokey.ru", " "), pair("", "")), countries: [pair("", "Япония"), pair("JST", "Япония")] })).toEqual([
    "«Домен → поставщик», строка «nokey.ru»: не заполнено «Поставщик»", "«Изготовитель → страна», строка «Япония»: не заполнено «Изготовитель»"]);
});
