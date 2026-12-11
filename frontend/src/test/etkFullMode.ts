import { afterEach, beforeEach, vi, type MockInstance } from "vitest";
import { etkSheetModeKey } from "../etkSheetMode";

/** Лист ТК открывается «У станка» (etkSheetMode.tsx). Тесты, которые проверяют карточку операции «Полного по СТО»
 *  (вход, оснастка, ход операции, дефекты, результат — как до листа «У станка»), открывают лист в этом режиме у любого
 *  сотрудника: выбор режима читается из localStorage, поэтому чтение ключа режима подменено на «full» перед каждым
 *  тестом (и после `localStorage.clear()` в самом тесте); после теста подмена снята. */
export function etkSheetFullMode() {
  const prefix = etkSheetModeKey("").replace(/-$/, "");
  let spy: MockInstance<Storage["getItem"]> | null = null;
  beforeEach(() => {
    const read = Storage.prototype.getItem;
    spy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(function getItem(this: Storage, key: string) {
      return key.startsWith(prefix) ? "full" : read.call(this, key);
    });
  });
  afterEach(() => { spy?.mockRestore(); spy = null; });
}
