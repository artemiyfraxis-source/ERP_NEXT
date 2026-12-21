/* Телефон и трек-номер: одно правило для клиента и сервера (`normalize_phone_input` / `normalize_track_input` в
   backend/app/modules/shipping/domain.py). Сохранённые значения не переписываются: проверка и приведение к одной форме
   работают, только когда человек меняет само поле. */

export const PHONE_PROBLEM = "Телефон: 10 цифр после +7 (иностранный номер — с «+» и 8–15 цифрами)";
export const PHONE_RUSSIA = "Телефон: для России номер начинается с +7";
export const PHONE_ONE = "Телефон: один номер в поле";
export const TRACK_PROBLEM = "Трек-номер: только латинские буквы, цифры и дефис, не длиннее 40 знаков";
export const TRACK_SHORT = "Короткий трек — проверьте: обычно 6+ знаков";
const DASH = "—";
const EXTENSION = /\s*(?:доб(?:авочный)?\.?|вн(?:утр(?:енний)?)?\.?|ext\.?|#)\s*(\d{1,6})\s*$/i;

const manyNumbers = (text: string) => (text.match(/\+/g) ?? []).length > 1 || /[,;/]/.test(text) || /\d{5,}\D+\d{5,}/.test(text.replace(/[()\-.]/g, ""));

/** Одна каноническая форма «+7 XXX XXX-XX-XX» (с добавочным — «… доб. 123»); иностранный номер с «+» и 8–15 цифрами
 *  остаётся как введён. Пусто и «—» («данных нет») допустимы. Иначе — `null`. */
export function canonicalPhone(raw: string): string | null {
  let text = raw.replace(/\s+/g, " ").trim();
  if (!text || text === DASH) return text;
  let extension = "";
  const found = EXTENSION.exec(text);
  if (found) { extension = found[1]; text = text.slice(0, found.index).trim(); }
  if (!text || manyNumbers(text) || /[^\d\s()+\-.]/.test(text) || (text.includes("+") && !text.startsWith("+"))) return null;
  const digits = text.replace(/\D/g, "");
  const suffix = extension ? ` доб. ${extension}` : "";
  if (text.startsWith("+") && !digits.startsWith("7")) {
    return digits.startsWith("0") || digits.startsWith("89") || digits.length < 8 || digits.length > 15 ? null : text + suffix;
  }
  let national = "";
  if (text.startsWith("+")) national = digits.length === 11 ? digits.slice(1) : "";
  else if (digits.length === 11 && "78".includes(digits[0])) national = digits.slice(1);
  else if (digits.length === 10) national = digits;
  if (national.length !== 10) return null;
  return `+7 ${national.slice(0, 3)} ${national.slice(3, 6)}-${national.slice(6, 8)}-${national.slice(8)}${suffix}`;
}

/** Текст ошибки под полем или пусто. */
export function phoneProblem(raw: string): string {
  if (canonicalPhone(raw) !== null) return "";
  const text = raw.replace(/\s+/g, " ").trim().replace(EXTENSION, "");
  if (manyNumbers(text)) return PHONE_ONE;
  if (text.startsWith("+") && text.replace(/\D/g, "").startsWith("89")) return PHONE_RUSSIA;
  return PHONE_PROBLEM;
}

/** При потере фокуса: каноническая форма, а то, что не разобрать, остаётся как введено (ошибка — под полем). */
export const normalizePhone = (raw: string): string => canonicalPhone(raw) ?? raw.trim();

/** Трек: без пробелов, латиница заглавными; буквы, цифры, дефис; до 40 знаков (короче 6 — предупреждение, не отказ). «—» и «САМОВЫВОЗ» — как есть. */
const LOOKALIKES: Record<string, string> = {};
"АВЕКМНОРСТХавекмнорстх".split("").forEach((letter, index) => { LOOKALIKES[letter] = "ABEKMHOPCTXabekmhopctx"[index]; });
export function canonicalTrack(raw: string): string | null {
  const text = raw.replace(/\s+/g, "");
  if (!text || text === DASH) return text;
  if (text.toUpperCase() === "САМОВЫВОЗ") return "САМОВЫВОЗ";
  const latin = text.replace(/[АВЕКМНОРСТХавекмнорстх]/g, (letter) => LOOKALIKES[letter]).toUpperCase();
  return /^[0-9A-Z-]{1,40}$/.test(latin) ? latin : null;
}
/** Предупреждение под полем (не блокирует): трек короче 6 знаков или из одной повторяющейся цифры. */
export const TRACK_REPEAT = "Одни и те же цифры — проверьте трек";
export const trackWarning = (raw: string): string => {
  const track = canonicalTrack(raw);
  if (!track || track === "—" || track === "САМОВЫВОЗ") return "";
  if (track.length < 6) return TRACK_SHORT;
  return /^(\d)\1*$/.test(track) ? TRACK_REPEAT : "";
};
export const trackProblem = (raw: string): string => (canonicalTrack(raw) === null ? TRACK_PROBLEM : "");
export const normalizeTrack = (raw: string): string => canonicalTrack(raw) ?? raw.trim();
