import { expect, it } from "vitest";
import { SCAN_MAX_GAP_MS, SCAN_MIN_LENGTH, SCAN_PAUSE_MS, ScanReader, type ScanKey } from "./scanKeys";

/** Клавиши с их паузами, мс: `[клавиша, пауза]` или просто клавиша через 10 мс. Возвращает, как прочитана последняя. */
let clock = 0;
type Press = string | [key: string, gap: number];
function read(reader: ScanReader, presses: Press[], extra: Partial<KeyboardEvent> = {}): ScanKey | null {
  let seen: ScanKey | null = null;
  for (const press of presses) {
    const [key, gap] = typeof press === "string" ? [press, 10] as const : press;
    clock += gap;
    seen = reader.read({ key, timeStamp: clock, ctrlKey: false, metaKey: false, altKey: false, isComposing: false, ...extra });
  }
  return seen;
}
const at = () => ({ key: "", timeStamp: clock, ctrlKey: false, metaKey: false, altKey: false, isComposing: false });
const CODE = [..."FRX.831K"], FAR: Press = ["Escape", 60_000];

it("a code in the tempo of a scanner and what ends it: Enter, Tab, a space, the late Enter of a radio one", () => {
  for (const end of ["Enter", "Tab", " ", ["Enter", SCAN_PAUSE_MS] as Press]) {
    expect(read(new ScanReader(), [...CODE, end])).toMatchObject({ end: true, scanned: true, typed: 8, sinceEnd: Infinity });
  }
  expect(read(new ScanReader(), [...CODE, "Enter"])!.code).toBe("FRX.831K");
  expect(read(new ScanReader(), [...CODE, ["Enter", SCAN_PAUSE_MS + 1]])).toMatchObject({ scanned: false, typed: 0 });   // это уже человек
});

it("a person is told by the tempo and by how little is typed at once", () => {
  expect(read(new ScanReader(), [...CODE.map((key): Press => [key, SCAN_MAX_GAP_MS + 1]), "Enter"])).toMatchObject({ scanned: false, typed: 8 });   // набрано — да, скан — нет
  expect(read(new ScanReader(), [...CODE.slice(0, SCAN_MIN_LENGTH - 1), "Enter"])).toMatchObject({ scanned: false, typed: 3 });
  expect(read(new ScanReader(), ["Enter"])).toEqual({ sign: false, end: true, typed: 0, code: "", scanned: false, sinceEnd: Infinity });
  expect(read(new ScanReader(), [" ", " "])).toMatchObject({ typed: 0, sign: true, end: true });   // пробел сам по себе — нажатие
  expect(read(new ScanReader(), ["а", ["б", SCAN_PAUSE_MS + 1]])).toMatchObject({ typed: 0, code: "б" });
});

it("Shift before a capital keeps the tempo; a shortcut and an input method are not typing", () => {
  const shifted = CODE.flatMap((key): Press[] => [["Shift", 40], [key, 40]]);   // 80 мс между знаками, но не между клавишами
  expect(read(new ScanReader(), [...shifted, "Enter"])).toMatchObject({ scanned: true, code: "FRX.831K" });
  const reader = new ScanReader();
  expect(read(reader, CODE, { ctrlKey: true })).toBeNull();
  expect(read(reader, CODE, { isComposing: true })).toBeNull();
  expect(read(reader, ["Enter"])).toMatchObject({ scanned: false, typed: 0 });
});

it("the second end of a scan is told from a press of a person by the time since the first, and two scans in a row are two codes", () => {
  const reader = new ScanReader();
  read(reader, [...CODE, "Tab"]);
  reader.take(at());
  expect(read(reader, [["Enter", 40]])).toMatchObject({ sinceEnd: 40, typed: 0, scanned: false });
  expect(read(reader, [["Enter", 900]])!.sinceEnd).toBe(940);   // считаем от принятого конца, а не от последней клавиши
  expect(read(reader, [" ", "Enter"])!.sinceEnd).toBe(960);
  expect(read(reader, ["г", "Enter"])!.sinceEnd).toBe(Infinity);   // набирают дальше — уже человек
  expect(read(reader, [...CODE, "Enter", ..."CI.042", "Enter"])!.code).toBe("CI.042");
});

it("a space inside a code belongs to it, whoever has taken it for the end", () => {
  expect(read(new ScanReader(), [..."FR 831", "Enter"])).toMatchObject({ scanned: true, code: "FR 831" });
  const reader = new ScanReader();
  read(reader, [..."FRX8", " "]);
  reader.take(at());
  expect(read(reader, ["3"])).toMatchObject({ code: "FRX8 3", typed: 0 });   // продолжение того же кода, а не новые три буквы
});

it("another key breaks the code; what was typed into a field is forgotten", () => {
  const reader = new ScanReader();
  expect(read(reader, [..."FRX", "ArrowLeft", "8", "Enter"])).toMatchObject({ scanned: false, code: "8" });
  read(reader, [FAR, ...CODE]);
  reader.forget();
  expect(read(reader, ["Enter"])).toMatchObject({ scanned: false, typed: 0 });
});
