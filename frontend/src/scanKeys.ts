/* Сканер штрихкода печатает «в клавиатуру»: код быстрой очередью, в конце Enter, Tab или пробел, бывает и два из них. Узнаём его везде
   одинаково — одно чтение клавиш, одни сроки; что с ним делать, решает место. Вопрос и окно, где клавиши нажимают только рукой, его не
   принимают (`PageWindow`), поле со словами возвращает, что в нём было (`useHandTyped`), стенд открывает отсканированное (`useVnaScan`). */

/** Самый большой промежуток между клавишами одного скана, мс: сканеры шлют 5–30, человек — от 80. */
export const SCAN_MAX_GAP_MS = 50;
/** Меньше знаков — не скан: две-три клавиши подряд так же быстро нажимает и человек. */
export const SCAN_MIN_LENGTH = 4;
/** Длиннее — не скан (залипшая клавиша). */
export const SCAN_MAX_LENGTH = 128;
/** Enter радиосканера отстаёт от кода: в пределах этой паузы (мс) он ещё его конец. */
export const SCAN_PAUSE_MS = 1000;
/** Второй конец того же скана (Tab и Enter, пробел и Enter) идёт за первым не позже, мс: после него вопросу отвечает уже человек. Полю со
 *  словами спешить некуда — там ждут столько же, сколько отставший Enter, SCAN_PAUSE_MS. */
export const SCAN_TAIL_MS = 100;

/** Сканер шлёт Shift перед заглавной буквой: это не знак и не разрыв. */
const MODIFIERS = new Set(["Shift", "CapsLock", "AltGraph", "Control", "Alt", "Meta"]);
const ENDS = new Set(["Enter", "Tab", " "]);

type KeyPress = Pick<KeyboardEvent, "key" | "timeStamp" | "ctrlKey" | "metaKey" | "altKey" | "isComposing">;

export interface ScanKey {
  /** Печатает знак; пробел — и знак, и конец. */
  sign: boolean;
  /** Enter, Tab или пробел: ими скан кончается. */
  end: boolean;
  /** Сколько знаков набрано перед ней в любом темпе, с паузами не дольше SCAN_PAUSE_MS. Для вопроса хватает и одного. */
  typed: number;
  /** Знаки в темпе сканера, вместе с ней. */
  code: string;
  /** Перед ней — скан: не меньше SCAN_MIN_LENGTH знаков в темпе сканера, последний — не раньше SCAN_PAUSE_MS назад. */
  scanned: boolean;
  /** Сколько прошло с конца скана, который уже приняли (`take`), если после него ничего не набирали, мс: второй его конец идёт следом. */
  sinceEnd: number;
}

/** Клавиши одного слушателя подряд. Время — самой клавиши (`timeStamp`), а не обработчика: занятая страница отдаёт набранное пачкой, и
 *  человек выглядел бы сканером, а отставший Enter сканера — человеком. */
export class ScanReader {
  private code = "";
  private typed = 0;
  private last = Number.NEGATIVE_INFINITY;
  private taken = Number.NEGATIVE_INFINITY;

  /** null — не набор: модификатор, сочетание клавиш, ввод через IME. */
  read(event: KeyPress): ScanKey | null {
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return null;
    const at = event.timeStamp, pause = at - this.last;
    if (MODIFIERS.has(event.key)) { if (pause <= SCAN_MAX_GAP_MS) this.last = at; return null; }
    if (pause > SCAN_PAUSE_MS) this.typed = 0;
    const sign = event.key.length === 1, end = ENDS.has(event.key), typed = this.typed;
    const scanned = this.code.length >= SCAN_MIN_LENGTH && pause <= SCAN_PAUSE_MS, sinceEnd = at - this.taken;
    if (sign) {
      if (!end) this.taken = Number.NEGATIVE_INFINITY;   // набирают дальше — уже человек
      this.code = pause > SCAN_MAX_GAP_MS ? event.key : this.code + event.key;
      if (typed || !end) this.typed += 1;   // пробел сам по себе — нажатие, а не набор
      this.last = at;
    }
    const code = this.code;
    if (!sign) this.code = "";
    return { sign, end, typed, code, scanned, sinceEnd };
  }

  /** Эту клавишу приняли за конец скана: набранное перед ней кончилось. */
  take(event: KeyPress): void { this.typed = 0; this.taken = event.timeStamp; }

  /** Набирали не сюда: в поле, где печатают как всегда. */
  forget(): void { this.typed = 0; this.code = ""; }
}
