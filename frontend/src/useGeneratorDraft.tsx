import { useEffect, useRef, useState } from "react";
import { ApiError, generatorDraftApi, type GeneratorDraftRecord } from "./api";
import { formatServerClock, formatServerDateTime, parseServerTime } from "./serverTime";

/*
 * Черновик генератора ТК (владелец 10.10: «ввёл данные и переключился — всё слетело»; 11.10 — и на другом компьютере).
 * Форма генератора живёт в состоянии компонента, а вкладки карточки проекта и смена КБ его размонтируют. Рабочее
 * состояние формы пишется в хранилище браузера за пользователем, проектом и КБ: через секунду после последней правки и
 * сразу при уходе (размонтирование, скрытие вкладки, закрытие страницы). Каждая запись несёт номер ревизии: другая
 * вкладка, записавшая более новый черновик, не перезаписывается. Пишутся только правки пользователя: засев формы и
 * автоподбор шаблонов черновиком не считаются.
 *
 * Сервер — второй слой: через пару секунд после записи в браузер черновик уходит на сервер (свой у каждого человека)
 * поверх версии, которую этот компьютер видел последней; при уходе — сразу. При открытии берётся более новый из двух:
 * копия этого компьютера или серверная (по версии, а если менялись оба — по времени). Сервер недоступен — черновик
 * остаётся в браузере и уходит на сервер со следующей правкой или открытием. Черновик, сделанный не поверх текущей
 * сборки ЭТК, не открывается. «Создать» и «Отбросить» убирают черновик и здесь, и на сервере.
 */

const PREFIX = "erp-tcgen-draft";
const FORMAT = 1;
export const OFFLINE_TEXT = "Черновик сохранён на этом компьютере (сервер недоступен)";
/** Черновик старого или битого формата (e4, 17.12): не открывается, форма — по засеву. */
export const BROKEN_TEXT = "Черновик формы старого формата или повреждён — отброшен, открыта форма по составу.";
/** Черновик правильной формы, на котором генератор не смог посчитать сборку (ошибка генератора, 1462): не удаляется —
 *  копия в браузере под своим ключом, серверный остаётся; форма открыта по засеву, черновик можно открыть снова. */
export const KEPT_TEXT = "Черновик формы не открылся: генератор не смог по нему посчитать сборку. Черновик сохранён, форма открыта по составу — пока вы не выберете, правки здесь не сохраняются.";
/** Отложенные копии черновика, что не открылся: браузерная и серверная — под своими ключами (1462). */
/** Черновик этого компьютера не открылся (отложен), а серверный — открылся: правки снова сохраняются (1462). */
export const SERVER_OPENED_TEXT = "Черновик этого компьютера не открылся и сохранён отдельно; открыт черновик с сервера — правки сохраняются.";
export const keptKey = (key: string, from: "local" | "server" = "local") => `${key}:не-открылся${from === "server" ? ":сервер" : ""}`;

/** server — версия серверного черновика, поверх которой сделана запись (0 — на сервере его не было); synced — запись
 *  уже на сервере. У записей до 11.10 этих полей нет: они считаются ещё не отправленными. */
type Stored<T> = { v: number; rev: number; savedAt: string; built: string; value: T; server?: number; synced?: boolean };

export type DraftServer = {
  get: (project: string, index: string) => Promise<{ draft: GeneratorDraftRecord | null }>;
  save: (project: string, index: string, body: { payload: unknown; build_fingerprint: string; base_version: number }, keepalive?: boolean) => Promise<GeneratorDraftRecord>;
  remove: (project: string, index: string) => Promise<unknown>;
};

export type DraftStatus =
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "saved"; at: string }
  /** Сохранён только в этом браузере (сервер недоступен или отказал). */
  | { kind: "local"; text: string }
  /** Выбор при открытии между этим компьютером и сервером. */
  | { kind: "note"; text: string }
  | { kind: "error"; text: string };

type Target = { key: string; project: string; index: string };

export function draftKey(user: string, project: string, index: string) {
  return `${PREFIX}:${user}:${project}:${index}`;
}

/** Отпечаток собранной конфигурации карты: черновик действует, пока ЭТК не пересобрали поверх него. */
export function buildMark(document: Record<string, unknown> | null | undefined): string {
  const text = JSON.stringify(document?.build_config ?? null);
  let hash = 5381;
  for (let i = 0; i < text.length; i += 1) hash = ((hash << 5) + hash + text.charCodeAt(i)) | 0;
  return `${text.length}:${(hash >>> 0).toString(36)}`;
}

function read<T>(key: string): Stored<T> | null {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    const stored = JSON.parse(raw) as Stored<T>;
    return stored && stored.v === FORMAT && typeof stored.rev === "number" && stored.value ? stored : null;
  } catch { return null; }
}

function store<T>(key: string, record: Stored<T>) {
  try { window.localStorage.setItem(key, JSON.stringify(record)); } catch { /* хранилище недоступно — останется серверная копия */ }
}

function remove(key: string) {
  try { window.localStorage.removeItem(key); } catch { /* хранилище недоступно — удалять нечего */ }
}

const isPlain = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const isRecord = (value: unknown): value is GeneratorDraftRecord =>
  isPlain(value) && typeof value.version === "number" && typeof value.updated_at === "string" && isPlain(value.payload);

/** Черновик старой версии формы: недостающие поля берутся из засева, чтобы форма не падала на новом поле. Так читается черновик без своего `format`. */
function mergeSeed<T>(seed: T, stored: T): T {
  if (!isPlain(seed) || !isPlain(stored)) return stored;
  const out: Record<string, unknown> = { ...seed };
  for (const [key, value] of Object.entries(stored)) {
    out[key] = isPlain(seed[key]) && isPlain(value) ? { ...seed[key], ...value } : value;
  }
  return out as T;
}

export const clockText = (iso: string) => formatServerClock(iso);
export const stampText = (iso: string) => formatServerDateTime(iso);

const serverConflictText = (at: string | null | undefined) =>
  `Черновик изменён на другом устройстве${at ? ` в ${clockText(at)}` : ""} — на сервере оставлен он, правки здесь сохраняются только на этом компьютере. Откройте генератор заново: откроется более новый.`;

export function useGeneratorDraft<T>({ user, project, index, document, value, apply, validate, format, delay = 1000, server = generatorDraftApi, serverDelay = 2000 }: {
  /** Нет пользователя — черновик не ведётся (чужой черновик на общем компьютере цеха не открывается). */
  user?: string;
  project: string;
  index: string;
  document: Record<string, unknown> | null | undefined;
  value: T;
  apply: (value: T) => void;
  /** Черновик, слитый с засевом, годен для формы (e4, 17.12: старый/битый черновик ронял весь раздел). false — черновик
   *  отбрасывается (в браузере; серверный — и на сервере), форма открывается по засеву со строкой BROKEN_TEXT. */
  validate?: (value: T) => boolean | "error";
  /** Как черновик ложится в хранилище (`write`) и читается оттуда (`read`: чего он не знал — из засева карты `base`). */
  format?: { write: (value: T) => unknown; read: (base: T, stored: unknown) => T };
  delay?: number;
  /** Серверный слой; null — черновик только в браузере. */
  server?: DraftServer | null;
  /** Пауза после записи в браузер до отправки на сервер. */
  serverDelay?: number;
}) {
  const key = user ? draftKey(user, project, index) : "";
  const [status, setStatus] = useState<DraftStatus>({ kind: "idle" });
  const [restored, setRestored] = useState<{ savedAt: string } | null>(null);
  // known — что лежит в хранилище от этой вкладки: ключ, ревизия, состояние формы (JSON); пока key ≠ known.key, форма
  // ещё не открыта для этой КБ и правки не пишутся. base — версия серверного черновика, известная этой вкладке;
  // conflict — другая вкладка записала новее; blocked — сервер держит черновик новее (с другого устройства);
  // offline — последний обмен с сервером не удался; epoch — номер открытия (ответ на старое открытие не применяется).
  // seed — форма без черновика: её открывают и к ней возвращает «Отбросить»; fill — чем дополняют черновик, который чего-то не знал.
  const known = useRef({
    key: "", project: "", index: "", rev: 0, json: "", seed: null as T | null, fill: null as T | null, base: 0,
    conflict: false, blocked: false, offline: false, epoch: 0, held: false,
  });
  const armed = useRef(false);
  const pending = useRef<{ key: string; json: string; value: T; timer: ReturnType<typeof setTimeout> } | null>(null);
  const pushTimer = useRef<{ target: Target; timer: ReturnType<typeof setTimeout> } | null>(null);
  // Одна отправка за раз: следующая ждёт ответа на предыдущую (версия, поверх которой писать, приходит в ответе).
  const inflight = useRef<{ done: Promise<void>; next: { target: Target; keepalive: boolean } | null } | null>(null);
  // Отправленное без ответа (связь оборвалась), по ключу черновика.
  const lost = useRef(new Map<string, string>());
  const live = useRef({ value, document, apply, server, validate, format });
  live.current = { value, document, apply, server, validate, format };
  /** Черновик на запись и из хранилища. */
  const packed = (next: T): T => (live.current.format ? live.current.format.write(next) as T : next);
  const complete = (stored: T): T => { const { fill } = known.current; return live.current.format ? live.current.format.read(fill as T, stored) : mergeSeed(fill as T, stored); };
  /** Годен ли черновик: проверка формы; сама проверка упала — не годен. */
  /** true — открыть; false — черновик битый (неверная форма), отбросить; "error" — форма верная, но генератор на нём упал:
   *  не удалять (1462: ошибка генератора не должна уничтожать работу технолога). */
  const usable = (candidate: T): boolean | "error" => {
    const check = live.current.validate;
    if (!check) return true;
    try { return check(candidate); } catch { return "error"; }
  };
  /** Отложенный черновик: `main` — копию записать не удалось, оригинал оставлен на своём месте (его и открывать). */
  const [kept, setKept] = useState<{ key: string; savedAt: string; main?: boolean; opened?: boolean } | null>(null);
  /** Отложить черновик, что не открылся: копия под своим ключом, прочитанная обратно (записалась ли). Пока человек не выбрал
   *  («Открыть черновик снова» / «Начать заново, старый удалить»), форма не пишется ни в браузер, ни на сервер (`held`). */
  const keep = (target: string, record: Stored<T>, from: "local" | "server"): boolean => {
    store(keptKey(target, from), record);
    const back = read<T>(keptKey(target, from));
    const ok = !!back && JSON.stringify(back.value) === JSON.stringify(record.value);
    known.current.held = true;
    setKept({ key: target, savedAt: record.savedAt, ...(ok ? {} : { main: true }) });
    setStatus({ kind: "note", text: KEPT_TEXT });
    return ok;
  };
  const keptCopy = (target: string) => read<T>(keptKey(target, "local")) || read<T>(keptKey(target, "server"));
  const dropKept = (target: string) => { remove(keptKey(target, "local")); remove(keptKey(target, "server")); };

  const here = (target: Target) => known.current.key === target.key;
  const quiet = () => known.current.conflict || known.current.blocked;

  function write(job: { key: string; json: string; value: T }) {
    const state = known.current;
    if (state.key !== job.key || state.conflict || state.held) return;
    try {
      const current = read<T>(job.key);
      if (current && current.rev > state.rev) {
        state.conflict = true;
        setStatus({ kind: "error", text: `Черновик изменён в другой вкладке в ${clockText(current.savedAt)} — оставлен он, правки здесь не сохранены. Откройте генератор заново.` });
        return;
      }
      const record: Stored<T> = {
        v: FORMAT, rev: state.rev + 1, savedAt: new Date().toISOString(), built: buildMark(live.current.document), value: packed(job.value),
        server: state.base, synced: false,
      };
      window.localStorage.setItem(job.key, JSON.stringify(record));
      state.rev = record.rev; state.json = job.json;
      if (!state.blocked) setStatus(state.offline ? { kind: "local", text: OFFLINE_TEXT } : { kind: "saved", at: record.savedAt });
      schedulePush({ key: state.key, project: state.project, index: state.index });
    } catch {
      setStatus({ kind: "error", text: "Черновик не сохранён: хранилище браузера недоступно." });
    }
  }

  function flush(keepalive = false) {
    const job = pending.current;
    if (job) {
      clearTimeout(job.timer);
      pending.current = null;
      write(job);
    }
    const queued = pushTimer.current;
    if (queued) {
      clearTimeout(queued.timer);
      pushTimer.current = null;
      push(queued.target, keepalive);
    }
  }

  function cancel() {
    if (pending.current) clearTimeout(pending.current.timer);
    pending.current = null;
    if (pushTimer.current) clearTimeout(pushTimer.current.timer);
    pushTimer.current = null;
  }

  function schedulePush(target: Target) {
    if (!live.current.server) return;
    if (pushTimer.current) clearTimeout(pushTimer.current.timer);
    pushTimer.current = { target, timer: setTimeout(() => { pushTimer.current = null; push(target); }, serverDelay) };
  }

  /** Отправить на сервер то, что лежит в браузере за этой КБ, если оно ещё не там. */
  function push(target: Target, keepalive = false) {
    const api = live.current.server;
    if (!api) return;
    if (inflight.current) { inflight.current.next = { target, keepalive }; return; }
    const record = read<T>(target.key);
    if (!record || record.synced || (here(target) && (quiet() || known.current.held))) return;
    const sent = { rev: record.rev, json: JSON.stringify(record.value) };
    const slot: { done: Promise<void>; next: { target: Target; keepalive: boolean } | null } = { done: Promise.resolve(), next: null };
    inflight.current = slot;
    slot.done = api.save(target.project, target.index, { payload: record.value, build_fingerprint: record.built, base_version: record.server ?? 0 }, keepalive)
      .then((saved) => {
        if (!isRecord(saved)) throw new Error("bad answer");
        adopt(target, saved, sent.rev);
      })
      .catch((reason) => refused(target, reason, sent))
      .finally(() => {
        inflight.current = null;
        if (slot.next) push(slot.next.target, slot.next.keepalive);
      });
  }

  /** Сервер принял черновик: запись в браузере помнит его версию (и что она уже там, если правок с тех пор не было). */
  function adopt(target: Target, saved: GeneratorDraftRecord, rev: number) {
    lost.current.delete(target.key);
    const current = read<T>(target.key);
    if (current) store(target.key, { ...current, server: saved.version, synced: current.rev === rev });
    if (!here(target)) return;
    const state = known.current;
    state.base = saved.version; state.offline = false;
    // Идущая правка и выбор при открытии остаются на виду; иначе — время сохранения.
    if (!quiet()) setStatus((now) => (now.kind === "pending" || now.kind === "note" ? now : { kind: "saved", at: current?.savedAt ?? saved.updated_at }));
    if (current && current.rev !== rev) schedulePush(target);
  }

  async function refused(target: Target, reason: unknown, sent: { rev: number; json: string }) {
    const api = live.current.server;
    if (reason instanceof ApiError && reason.status === 409 && api) {
      // Свой же прошлый ответ мог не дойти, а черновик — исчезнуть между чтением и записью: смотрим, что на сервере.
      let draft: GeneratorDraftRecord | null = null;
      try {
        const answer = await api.get(target.project, target.index);
        draft = isRecord(answer?.draft) ? answer.draft : null;
      } catch {
        if (here(target)) { known.current.offline = true; if (!quiet()) setStatus({ kind: "local", text: OFFLINE_TEXT }); }
        return;
      }
      const current = read<T>(target.key);
      const held = draft ? JSON.stringify(draft.payload) : "";
      const sameAsSent = !!draft && held === sent.json;
      if (!draft || sameAsSent || held === lost.current.get(target.key)) {
        lost.current.delete(target.key);
        const version = draft ? draft.version : 0;
        const synced = sameAsSent && current?.rev === sent.rev;
        if (current) store(target.key, { ...current, server: version, synced });
        // Другая КБ уже открыта — её черновик уйдёт на сервер при следующем открытии.
        if (here(target)) { known.current.base = version; if (current && !synced) schedulePush(target); }
        return;
      }
      if (here(target)) {
        known.current.blocked = true;
        setStatus({ kind: "error", text: serverConflictText(draft.updated_at) });
      }
      return;
    }
    // Запись без ответа могла дойти: если сервер потом скажет «изменён», а там именно она — это не чужая правка.
    if (!(reason instanceof ApiError)) lost.current.set(target.key, sent.json);
    if (!here(target)) return;
    known.current.offline = true;
    if (quiet()) return;
    const text = reason instanceof ApiError && reason.status === 413 ? reason.message : OFFLINE_TEXT;
    setStatus({ kind: "local", text });
  }

  /** Форма засеяна для этой КБ: вернуть черновик, сделанный поверх текущей сборки, или засев как есть. Серверная копия
   *  сверяется следом: более новая заменяет форму, пока пользователь её не трогал. `fill` — чем дополнить черновик, если не засевом: форма, подобранная по
   *  выданной сборке, — не то, с чем черновик набирали. */
  function open(seed: T, fill: T = seed): T {
    flush();
    armed.current = false;
    const epoch = known.current.epoch + 1;
    known.current = {
      key, project, index, rev: 0, json: JSON.stringify(seed), seed, fill, base: 0,
      conflict: false, blocked: false, offline: false, epoch, held: false,
    };
    setStatus({ kind: "idle" });
    setRestored(null);
    if (!key) return seed;
    let result = seed;
    let stored = read<T>(key);
    if (stored && stored.built !== buildMark(live.current.document)) { remove(key); stored = null; }
    setKept(null);
    // Отложенная копия другой сборки карты (ЭТК с тех пор пересобрали) — как обычный черновик выше: не предлагается, убирается.
    const mark = buildMark(live.current.document);
    (["local", "server"] as const).forEach((from) => { const copy = read<T>(keptKey(key, from)); if (copy && copy.built !== mark) remove(keptKey(key, from)); });
    const kept0 = keptCopy(key);
    if (kept0) setKept({ key, savedAt: kept0.savedAt });
    const verdict = stored ? usable(complete(stored.value)) : true;
    if (stored && verdict === false) {
      remove(key);
      stored = null;
      setStatus({ kind: "note", text: BROKEN_TEXT });
    } else if (stored && verdict === "error") {
      // Оригинал убирается, только если копия действительно записана; иначе он остаётся на месте (форма его не перепишет: held).
      if (keep(key, stored, "local")) remove(key);
      stored = null;
    }
    if (stored) {
      result = complete(stored.value);
      Object.assign(known.current, { rev: stored.rev, json: JSON.stringify(result), base: stored.server ?? 0 });
      setRestored({ savedAt: stored.savedAt });
    }
    reconcile({ key, project, index }, epoch);
    return result;
  }

  /** Засев уточнён уже под открытым черновиком (форма выданной карты подобрана по её сборке): к нему вернёт «Отбросить». Черновик остаётся как есть, и более
   *  новый с сервера дополняется прежним засевом (`fill`), а не этой формой.
   *  false — черновика больше нет (отброшен, собран на другом устройстве): форму открывают заново. */
  function reseed(seed: T): boolean {
    const state = known.current;
    if (state.key !== key || !state.rev) return false;
    state.seed = seed;
    return true;
  }

  function reconcile(target: Target, epoch: number) {
    const api = live.current.server;
    if (!api) return;
    api.get(target.project, target.index).then((answer) => {
      const state = known.current;
      if (state.epoch !== epoch || state.conflict) return;
      const mark = buildMark(live.current.document);
      const seen = isRecord(answer?.draft) ? answer.draft : null;
      // Серверный черновик поверх другой сборки ЭТК не открывается; его версия — та, поверх которой писать.
      const remote = seen && seen.build_fingerprint === mark ? seen : null;
      const local = read<T>(target.key);
      if (!remote) {
        if (seen) {
          state.base = seen.version;
          if (local && !local.synced) { store(target.key, { ...local, server: seen.version }); push(target); }
          return;
        }
        if (!local) return;
        if (local.synced && (local.server ?? 0) > 0 && !armed.current) {
          // Был на сервере и исчез: собран или отброшен на другом устройстве — здесь он тоже не нужен.
          remove(target.key);
          Object.assign(state, { rev: 0, base: 0 });
          if (state.seed !== null) { state.json = JSON.stringify(state.seed); live.current.apply(state.seed); }
          setRestored(null);
          return;
        }
        state.base = 0;
        if (local.server) store(target.key, { ...local, server: 0, synced: false });
        if (!local.synced) push(target);
        return;
      }
      if (local && (local.server ?? 0) === remote.version) {
        state.base = remote.version;
        if (!local.synced) push(target);
        return;
      }
      // Сервер ушёл вперёд с тех пор, как этот компьютер видел его (или здесь копии нет).
      const localNewer = !!local && !local.synced && (parseServerTime(local.savedAt)?.getTime() ?? 0) > (parseServerTime(remote.updated_at)?.getTime() ?? 0);
      if (armed.current || localNewer) {
        // Форма здесь новее (или её уже правят): она уходит на сервер поверх только что прочитанной версии.
        state.base = remote.version;
        if (local) store(target.key, { ...local, server: remote.version, synced: false });
        if (localNewer) setStatus({ kind: "note", text: `Черновик на другом устройстве (${clockText(remote.updated_at)}) старее этого — оставлен этот.` });
        if (local) push(target);
        return;
      }
      if (local && !local.synced) {
        setStatus({ kind: "note", text: `Черновик изменён на другом устройстве в ${clockText(remote.updated_at)} — открыт он; правки этого компьютера от ${clockText(local.savedAt)} старее.` });
      }
      const value = complete(remote.payload as T);
      const verdict = usable(value);
      if (verdict === false) {
        // Серверный черновик старого/битого формата: убирается и там, форма остаётся как открыта.
        api.remove(target.project, target.index).catch(() => { /* уберётся при следующем открытии */ });
        state.base = 0;
        if (local) store(target.key, { ...local, server: 0, synced: false });
        setStatus({ kind: "note", text: BROKEN_TEXT });
        return;
      }
      if (verdict === "error") {
        // Генератор не смог посчитать по серверному черновику: на сервере он остаётся (форма поверх него не пишется, пока
        // человек не выбрал), здесь — копия под своим ключом.
        state.base = remote.version;
        keep(target.key, { v: FORMAT, rev: 0, savedAt: remote.updated_at, built: mark, value: remote.payload as T, server: remote.version, synced: true }, "server");
        return;
      }
      const record: Stored<T> = {
        v: FORMAT, rev: Math.max(local?.rev ?? 0, state.rev) + 1, savedAt: remote.updated_at, built: mark, value: packed(value),
        server: remote.version, synced: true,
      };
      store(target.key, record);
      Object.assign(state, { rev: record.rev, base: remote.version, json: JSON.stringify(value) });
      live.current.apply(value);
      setRestored({ savedAt: remote.updated_at });
      // Черновик этого компьютера не открылся и отложен, а серверный открылся — форма снова сохраняется (1462: иначе правки
      // поверх открытого серверного черновика молча терялись).
      if (state.held) { state.held = false; setStatus({ kind: "note", text: SERVER_OPENED_TEXT }); }
    }).catch(() => {
      const state = known.current;
      if (state.epoch !== epoch) return;
      state.offline = true;
      const local = read<T>(target.key);
      if (local && !local.synced && !quiet()) setStatus({ kind: "local", text: OFFLINE_TEXT });
    });
  }

  /** Убрать черновик и здесь, и на сервере (после отправки, которая уже в пути, — иначе она бы его вернула). */
  function drop() {
    cancel();
    const state = known.current;
    const api = live.current.server;
    if (state.key) {
      remove(state.key);
      if (api) {
        const target = { project: state.project, index: state.index };
        const before = inflight.current?.done ?? Promise.resolve();
        void before.then(() => api.remove(target.project, target.index)).catch(() => { /* останется на сервере до следующего открытия */ });
      }
    }
    armed.current = false;
    setRestored(null);
    setStatus({ kind: "idle" });
  }

  /** Сборка прошла: черновик больше не нужен, форма остаётся как есть. */
  function clear() {
    drop();
    // Отложенные копии сборка не трогает (1462): их убирает только человек («Удалить сохранённую копию», «Начать заново»).
    known.current.held = false;
    Object.assign(known.current, { rev: 0, base: 0, json: JSON.stringify(live.current.value), conflict: false, blocked: false });
  }

  /** «Отбросить»: черновик удаляется, форма возвращается к засеву. */
  function discard() {
    drop();
    const seed = known.current.seed;
    Object.assign(known.current, { rev: 0, base: 0, json: seed === null ? "" : JSON.stringify(seed), conflict: false, blocked: false });
    if (seed !== null) live.current.apply(seed);
  }

  useEffect(() => {
    const state = known.current;
    if (!key || state.key !== key || state.conflict || state.held) return;
    const json = JSON.stringify(value);
    // До первой правки пользователя изменения формы — засев и автоподбор: они становятся точкой отсчёта.
    if (!armed.current) { state.json = json; return; }
    if (json === state.json) {
      if (pending.current) { clearTimeout(pending.current.timer); pending.current = null; setStatus({ kind: "idle" }); }
      return;
    }
    if (pending.current) clearTimeout(pending.current.timer);
    const job = { key, json, value };
    pending.current = { ...job, timer: setTimeout(() => { pending.current = null; write(job); }, delay) };
    if (!state.blocked) setStatus({ kind: "pending" });
  }, [value, key]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const leave = () => flush(true);
    const hidden = () => { if (window.document.visibilityState === "hidden") flush(); };
    window.addEventListener("pagehide", leave);
    window.addEventListener("beforeunload", leave);
    window.document.addEventListener("visibilitychange", hidden);
    return () => {
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("beforeunload", leave);
      window.document.removeEventListener("visibilitychange", hidden);
      flush();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const touch = () => { armed.current = true; };
  /** На корень формы: любое действие пользователя внутри неё — правка, которую стоит сохранять. */
  const bind = { onPointerDownCapture: touch, onClickCapture: touch, onKeyDownCapture: touch, onInputCapture: touch, onChangeCapture: touch };
  /** Пользователь уже трогал форму после её открытия (клик, ввод) — засев и автоподбор не в счёт. */
  const touched = () => armed.current;
  /** «Открыть черновик снова»: сохранённая копия возвращается в форму без проверки (человек решил сам). */
  function reopenKept() {
    const state = known.current;
    if (!kept || kept.key !== state.key) return;
    // Копию записать не удалось — оригинал остался на своём ключе: открывается он.
    const record = keptCopy(state.key) || (kept.main ? read<T>(state.key) : null);
    if (!record || state.seed === null) return;
    const value = complete(record.value);
    const next: Stored<T> = { ...record, v: FORMAT, rev: state.rev + 1, synced: false, server: state.base };
    store(state.key, next);
    // Копии остаются, пока карту не соберут или человек их не удалит.
    Object.assign(state, { rev: next.rev, json: JSON.stringify(value), held: false });
    // Отложенные копии остаются, пока человек их не удалит; строка — уже без «Открыть снова».
    setKept(kept.main ? null : { ...kept, opened: true });
    setStatus({ kind: "idle" });
    setRestored({ savedAt: record.savedAt });
    live.current.apply(value);
  }
  /** «Начать заново, старый удалить»: отложенные копии и черновик — и здесь, и на сервере; форма — по засеву. */
  function startOver() {
    const state = known.current;
    if (!state.key) return;
    dropKept(state.key);
    state.held = false;
    setKept(null);
    discard();
  }
  /** «Удалить сохранённую копию»: только отложенные копии; форма и её черновик остаются. */
  function dropKeptCopies() {
    const state = known.current;
    if (!state.key || kept?.main) return;
    dropKept(state.key);
    setKept(null);
    // Копий больше нет — ждать выбора нечего: форма сохраняется (1462: иначе состояние «не сохраняется» оставалось без выхода).
    if (state.held) { state.held = false; setStatus({ kind: "idle" }); }
  }
  /** Ждёт ли форма выбора по отложенному черновику (пока ждёт — ничего не сохраняется). */
  const holding = () => known.current.held;
  return { open, reseed, clear, discard, bind, status, restored, touched, kept, reopenKept, startOver, dropKeptCopies, holding };
}

/** Строка у кнопки «Создать»: восстановленный черновик с «Отбросить» и состояние автосохранения. */
export function GeneratorDraftNote({ draft, label }: { draft: Pick<ReturnType<typeof useGeneratorDraft>, "status" | "restored" | "discard"> & Partial<Pick<ReturnType<typeof useGeneratorDraft>, "kept" | "reopenKept" | "startOver" | "dropKeptCopies" | "holding">>;
  /** «Черновик пересборки» (выданная ЭТК) / «Черновик формы»: восстановленное называется так, с датой и «не выпущен». */
  label?: string }) {
  const { status, restored } = draft;
  const text = status.kind === "pending" ? "Сохраняю черновик…"
    : status.kind === "saved" ? `Черновик сохранён ${clockText(status.at)}`
      : status.kind === "local" || status.kind === "note" || status.kind === "error" ? status.text : "";
  const kept = draft.kept && draft.reopenKept ? draft.kept : null;
  const saving = !!draft.holding && !draft.holding();
  if (!restored && !text && !kept) return null;
  const tone = status.kind === "error" ? "tone-danger" : status.kind === "local" ? "tone-warn" : undefined;
  return <div className="gen-draft" role="status">
    {restored && <span>{label ? <><strong className="gen-draft-state">{label} от {stampText(restored.savedAt)}, не выпущен</strong> · </> : <>Восстановлен несохранённый черновик от {stampText(restored.savedAt)} · </>}<button type="button" className="link-button" onClick={draft.discard}>Отбросить</button></span>}
    {text && <span className={tone}>{text}</span>}
    {kept?.opened && draft.dropKeptCopies && <span>Сохранённая копия черновика от {stampText(kept.savedAt)} · <button type="button" className="link-button" onClick={draft.dropKeptCopies}>Удалить сохранённую копию</button></span>}
    {kept && !kept.opened && <span>{kept.main ? `Черновик от ${stampText(kept.savedAt)} не открылся, отдельную копию записать не удалось — он оставлен на месте` : `Черновик от ${stampText(kept.savedAt)} сохранён отдельно`} · <button type="button" className="link-button" onClick={draft.reopenKept}>Открыть черновик снова</button>
      {/* Пока форма ждёт выбора — «Удалить сохранённую копию» не показывается (выход — «Начать заново»); показывается, когда форма снова сохраняется. */}
      {saving && !kept.main && draft.dropKeptCopies && <> · <button type="button" className="link-button" onClick={draft.dropKeptCopies}>Удалить сохранённую копию</button></>}
      {draft.startOver && <> · <button type="button" className="link-button" onClick={draft.startOver}>Начать заново, старый удалить</button></>}</span>}
  </div>;
}

/** Несохранённая в ЭТК форма генератора за этим человеком и КБ (браузер или сервер), сделанная поверх текущей сборки:
 *  время последней правки или null. Окно ЭТК говорит о ней, не открывая генератор («Черновик пересборки от …, не выпущен»). */
export function usePendingGeneratorDraft({ user, project, index, document, server = generatorDraftApi }: {
  user?: string; project: string; index: string; document: Record<string, unknown> | null | undefined; server?: DraftServer | null;
}): string | null {
  const mark = buildMark(document);
  const [found, setFound] = useState<{ key: string; at: string | null }>({ key: "", at: null });
  const key = user && project && index ? `${draftKey(user, project, index)}|${mark}` : "";
  useEffect(() => {
    if (!user || !key) return undefined;
    const local = read<unknown>(draftKey(user, project, index));
    const localAt = local && local.built === mark ? local.savedAt : null;
    setFound({ key, at: localAt });
    if (!server) return undefined;
    let live = true;
    server.get(project, index).then((answer) => {
      const draft = isRecord(answer?.draft) && answer.draft.build_fingerprint === mark ? answer.draft : null;
      if (!live || !draft) return;
      setFound((current) => (current.key !== key ? current
        : { key, at: !current.at || Date.parse(draft.updated_at) > Date.parse(current.at) ? draft.updated_at : current.at }));
    }).catch(() => undefined);
    return () => { live = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return found.key === key ? found.at : null;
}
