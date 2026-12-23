import type { Comp, Endpoint, GenState, WireEntry } from "./tcGenLogic";
import { COAX_MACHINES, restoreCoaxState, type CoaxMachineKey } from "./tcGenLogic";
import { markPrinterFromConfig } from "./tcGenMarks";

/*
 * Снимок формы генератора в собранной карте (владелец 14.10: «когда пересобираю, прошлые настройки должны сохраняться,
 * править только нужное»). При сборке типовой вкладки форма (GenState + правки БД.ТЕР + допданные коакса — тот же вид,
 * что хранит черновик) кладётся в `build_config.gen_state`; при открытии собранной карты форма берётся из него, а не из
 * засева. Строки состава в наборе нумеруются по порядку (`kit-N`) и сдвигаются, когда строку убирают, поэтому строки
 * сверяются по типу и артикулу: убранные уходят из формы вместе с кабелями и разъёмами, новые добавляются засевом.
 * Движок ЭТК ключ не читает — ЭТК от него не меняется.
 */

export const GEN_STATE_KEY = "gen_state";
const FORMAT = 1;

export type GenSnapshot = {
  v: number;
  /** Состав набора на момент сборки: id строки и ключ (тип + артикул) — по ключу строки находятся после сдвига id. */
  kit: Array<{ id: string; key: string }>;
  S: GenState;
  terEdits: Record<string, Record<string, string>>;
  coaxAdd: Record<string, Record<string, string>>;
  /** «Проверьте перед выпуском» формы, восстановленной из сборки (genConfigRestore): список едет со снимком, пока карту не выпустили. */
  lost?: string[];
};

/** Список «Проверьте перед выпуском» из снимка: нет его или записано не то — пустой. */
const lostLines = (value: unknown): string[] => (Array.isArray(value) ? value.filter((line): line is string => typeof line === "string" && line.trim() !== "") : []);

const kitKey = (c: Comp) => `${c.type || ""}|${c.art || c.name || ""}`.toLowerCase().trim();
const isPlain = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);

export function genSnapshot(components: Comp[], S: GenState, terEdits: GenSnapshot["terEdits"], coaxAdd: GenSnapshot["coaxAdd"], lost: string[] = []): GenSnapshot {
  return { v: FORMAT, kit: components.map((c) => ({ id: c.id, key: kitKey(c) })), S, terEdits, coaxAdd, ...(lost.length ? { lost } : {}) };
}

/** Сколько строк снимка есть в нынешнем составе (тип + артикул, дубли — по порядку) и сколько строк состава в снимке нет. */
export function snapshotKitMatch(components: Comp[], snap: GenSnapshot): { same: number; total: number; added: number } {
  const free = new Map<string, number>();
  components.forEach((c) => free.set(kitKey(c), (free.get(kitKey(c)) || 0) + 1));
  let same = 0;
  snap.kit.forEach((old) => { const left = free.get(old.key) || 0; if (left) { free.set(old.key, left - 1); same += 1; } });
  return { same, total: snap.kit.length, added: components.length - same };
}

/** Снимок из build_config собранной карты; нет или не тот формат — null (старая карта: форма засевается, как раньше). */
export function snapshotFromConfig(config: unknown): GenSnapshot | null {
  const raw = isPlain(config) ? config[GEN_STATE_KEY] : null;
  if (!isPlain(raw) || raw.v !== FORMAT || !Array.isArray(raw.kit) || !isPlain(raw.S) || !Array.isArray(raw.S.wires) || !Array.isArray(raw.S.endpoints)) return null;
  const lost = lostLines(raw.lost);
  return {
    v: FORMAT, kit: (raw.kit as GenSnapshot["kit"]).filter((item) => isPlain(item) && typeof item.id === "string"),
    S: withVswrReason(withMarkPrinter(raw.S as unknown as GenState, config), config),
    terEdits: isPlain(raw.terEdits) ? (raw.terEdits as GenSnapshot["terEdits"]) : {},
    coaxAdd: isPlain(raw.coaxAdd) ? (raw.coaxAdd as GenSnapshot["coaxAdd"]) : {},
    ...(lost.length ? { lost } : {}),
  };
}

/** «Чем печатаем» (10.12): снимок до поля — принтер по карте печати меток той сборки, чтобы пересборка не сменила его по расчёту. */
function withMarkPrinter(S: GenState, config: unknown): GenState {
  if (S.markPrint) return S;
  const printer = markPrinterFromConfig(config);
  return printer ? { ...S, markPrint: printer } : S;
}

/** «Почему КСВН не проверяется» (22.12): причину записали в сборку выданных карт, а снимка формы не коснулись — «Пересобрать» её
 *  теряла. Снимок с «Не проверять» без своей причины берёт её из сборки той же карты; другой режим её не получает. */
function withVswrReason(S: GenState, config: unknown): GenState {
  if (S.coax?.vswrMode !== "none" || S.coax.vswrReason !== undefined) return S;
  const coax = isPlain(config) && isPlain(config.coax) ? config.coax : null;
  const control = coax && isPlain(coax.vswrControl) ? coax.vswrControl : null;
  return control?.mode === "none" && typeof control.reason === "string" && control.reason.trim()
    ? { ...S, coax: { ...S.coax, vswrReason: control.reason } } : S;
}

/** Cards predating form snapshots retain the saved cut length and recipe, not today's seed defaults. */
export function restoreCoaxFromConfig(seed: GenState, config: unknown): GenState {
  if (!isPlain(config) || config.mode !== "coax" || !isPlain(config.coax)) return seed;
  const raw = config.coax;
  const ops = Array.isArray(config.ops) ? config.ops.filter(isPlain) : [];
  const cut = ops.find((op) => op.type === "coaxCut");
  const cutMachine = isPlain(cut?.machine) ? cut.machine.model : undefined;
  const text = (value: unknown, fallback = "") => value == null ? fallback : String(value);
  const side = (key: "sideA" | "sideB"): GenState["coax"]["sideA"] => {
    const saved = raw[key];
    if (!isPlain(saved) || !saved.article) return null;
    return { ...(seed.coax[key]?.art === saved.article ? seed.coax[key] : {}), art: String(saved.article), name: text(saved.connName),
      ...(saved.kind ? { kind: saved.kind as NonNullable<GenState["coax"]["sideA"]>["kind"] } : {}),
      ...(Array.isArray(saved.parts) ? { parts: saved.parts as NonNullable<GenState["coax"]["sideA"]>["parts"] } : {}) };
  };
  // Заводской номер на изделии и профиль этикетки (27.11): своё обозначение — только у «custom», у «КБ<n>» поле пустое.
  const serial = isPlain(raw.serial) ? raw.serial : null;
  const profile = isPlain(raw.labelProfile) ? raw.labelProfile : serial && isPlain(serial.profile) ? serial.profile : null;
  const pinA = isPlain(raw.sideA) ? text(raw.sideA.pinType, seed.coax.pinA) : seed.coax.pinA;
  const pinB = isPlain(raw.sideB) ? text(raw.sideB.pinType, seed.coax.pinB) : seed.coax.pinB;
  const covers = { coverA: "", coverB: "" };
  // Legacy generic covers were saved as counts, without an end. Allocate those counts
  // to eligible angled ends in A/B order; dedicated FAKRA seal/cap ops are separate.
  const available = (["A", "B"] as const).filter((end) =>
    isPlain(raw[end === "A" ? "sideA" : "sideB"]) && (end === "A" ? pinA : pinB) === "внутри корпуса");
  for (const op of ops) {
    if (op.opKey !== "coaxCapScrew" && op.opKey !== "coaxCapCrimp") continue;
    const count = Math.min(2, Math.max(0, Number(op.units ?? 1)));
    for (let i = 0; i < count; i++) {
      const end = available.shift();
      if (end) covers[end === "A" ? "coverA" : "coverB"] = op.opKey === "coaxCapScrew" ? "винт" : "обжим";
    }
  }
  const saved: Partial<GenState["coax"]> = {
    len: text(raw.cableLength), tutLen: text(raw.tutLength, seed.coax.tutLen),
    tutEnabled: ops.some((op) => op.type === "coaxCutTut" && op.markMaterial !== "tape"),
    sideA: side("sideA"), sideB: side("sideB"),
    pinA, pinB, ...covers,
    shield: text(raw.shieldType, seed.coax.shield),
    shieldB: isPlain(raw.sideB) ? text(raw.sideB.shield, seed.coax.shieldB) : seed.coax.shieldB,
    stripMode: ops.some((op) => op.type === "coaxCut" && Array.isArray(op.stripSides)) ? "machine" : "separate",
    stripB: ops.some((op) => op.type === "coaxStrip" && op.side === "B") || (Array.isArray(cut?.stripSides) && cut.stripSides.includes("B")),
    machine: (Object.keys(COAX_MACHINES) as CoaxMachineKey[]).find((key) => COAX_MACHINES[key].model === cutMachine) || "",
    ...(typeof raw.cables === "number" ? { cables: raw.cables } : {}),
    fakraCutStrip: raw.fakraCutStrip === true,
    lengthBasis: raw.lengthBasis === "finished" || raw.lengthBasis === "cut" ? raw.lengthBasis : undefined,
    finishedLength: raw.finishedLength == null ? undefined : text(raw.finishedLength),
    finishedLengthFrom: ["name", "calc", "bom", "user"].includes(String(raw.finishedLengthFrom))
      ? raw.finishedLengthFrom as GenState["coax"]["finishedLengthFrom"] : undefined,
    lPlusA: raw.lPlusA == null ? undefined : text(raw.lPlusA), lPlusB: raw.lPlusB == null ? undefined : text(raw.lPlusB),
    markMaterial: raw.markMaterial === "tape" || raw.markMaterial === "tube" ? raw.markMaterial : undefined,
    markProtect: raw.markProtect === true,
    marks: Array.isArray(raw.marks) ? raw.marks as GenState["coax"]["marks"] : undefined,
    connColor: isPlain(raw.connColor) ? raw.connColor as GenState["coax"]["connColor"] : undefined,
    ...(profile ? { labelProfile: profile as GenState["coax"]["labelProfile"] } : {}),
    ...(serial ? { serialMark: true, serialProduct: serial.productKind === "custom" ? text(serial.designation) : "",
      ...(serial.carrier === "tube" ? { markTubeLen: text(serial.tubeLengthMm) } : {}) } : {}),
  };
  return { ...seed, tab: "coax", coaxLenFrom: undefined, coax: restoreCoaxState(seed.coax, saved) };
}

/** Новые поля формы — из засева; отсутствующие настройки коакса сохраняют старый рецепт. */
function overSeed(seed: GenState, saved: GenState): GenState {
  const out: Record<string, unknown> = { ...seed };
  for (const [key, value] of Object.entries(saved)) {
    const base = (seed as unknown as Record<string, unknown>)[key];
    out[key] = isPlain(base) && isPlain(value) ? { ...base, ...value } : value;
  }
  out.coax = restoreCoaxState(seed.coax, saved.coax ?? {});
  return out as unknown as GenState;
}

export type Restored = { S: GenState; terEdits: GenSnapshot["terEdits"]; coaxAdd: GenSnapshot["coaxAdd"]; note: string };

/** Форма из снимка, сверенная с текущим составом: `seed` — засев по нынешнему набору (initState). */
export function restoreFromSnapshot(components: Comp[], seed: GenState, snap: GenSnapshot): Restored {
  // Строки состава: старый id → новый (по ключу, дубли — по порядку); не нашлась — убрана.
  const free = new Map<string, Comp[]>();
  components.forEach((c) => free.set(kitKey(c), [...(free.get(kitKey(c)) || []), c]));
  const idMap = new Map<string, string>();
  const used = new Set<string>();
  snap.kit.forEach((old) => {
    const hit = (free.get(old.key) || []).shift();
    if (hit) { idMap.set(old.id, hit.id); used.add(hit.id); }
  });
  const added = components.filter((c) => !used.has(c.id));
  const removed = snap.kit.filter((old) => !idMap.has(old.id));
  const addedIds = new Set(added.map((c) => c.id));
  const known = new Set(snap.kit.map((old) => old.id));
  // Id, которого не было в составе при сборке (ручной выбор «пусто», служебный), не трогаем; убранный — сбрасываем.
  const map = (id: string | undefined) => (!id ? id || "" : idMap.has(id) ? idMap.get(id)! : known.has(id) ? "" : id);

  let S = overSeed(seed, snap.S);
  // Кабели: убранные уходят, ссылки на них — тоже; новые строки состава приходят из засева с новыми номерами.
  const gone = new Set<number>();
  let wires: WireEntry[] = [];
  S.wires.forEach((w) => {
    if (w.compId && known.has(w.compId) && !idMap.has(w.compId)) gone.add(w.idx);
    else wires.push({ ...w, compId: map(w.compId), ...(w.jacketShrink ? { jacketShrink: { ...w.jacketShrink, mat: map(w.jacketShrink.mat) || "" } } : {}) });
  });
  let nextWireIdx = Math.max(S.nextWireIdx || 0, ...S.wires.map((w) => w.idx + 1), 0);
  seed.wires.filter((w) => w.compId && addedIds.has(w.compId)).forEach((w) => { wires.push({ ...w, idx: nextWireIdx }); nextWireIdx += 1; });
  const live = (idx: number) => !gone.has(idx);
  const dropKeys = <T,>(rec: Record<number, T> | undefined) => (rec ? Object.fromEntries(Object.entries(rec).filter(([k]) => live(Number(k)))) as Record<number, T> : rec);

  let nextEndpointId = Math.max(S.nextEndpointId || 0, S.endpoints.length);
  const endpoints: Endpoint[] = S.endpoints.map((e) => ({
    ...e, connId: map(e.connId), termId: map(e.termId), shrinkMat: e.shrinkMat ? map(e.shrinkMat) : e.shrinkMat,
    // ТУТ на чашки (1462): id строки состава позиционный — сдвиг состава не должен молча подменить трубку. Строка ушла —
    // «gone:…»: такой строки нет, форма спрашивает («выбранной трубки нет в составе»), а не берёт соседнюю.
    ...(e.tutMat ? { tutMat: map(e.tutMat) || `gone:${e.tutMat}` } : {}),
    wireIdxs: (e.wireIdxs || []).filter(live), ...(e.pins ? { pins: dropKeys(e.pins) } : {}),
  }));
  seed.endpoints.filter((e) => e.connId && addedIds.has(e.connId)).forEach((e) => {
    nextEndpointId += 1;
    endpoints.push({ ...e, id: `${e.side.toLowerCase()}${nextEndpointId}` });
  });

  const keep = (id: string) => map(id) || "";
  // Свивка и лужение хранят позиции среди кабелей с составом: после ухода кабеля позиции сдвигаются.
  const oldActive = snap.S.wires.filter((w) => w.compId).map((w) => w.idx);
  const newActive = wires.filter((w) => w.compId).map((w) => w.idx);
  const posOf = (oldPos: number) => (oldActive[oldPos] === undefined ? -1 : newActive.indexOf(oldActive[oldPos]));
  const posList = (list: number[] | null) => (list === null ? null : list.map(posOf).filter((pos) => pos >= 0));
  S = {
    // «Длина взята из состава» у формы снимается, когда её набрали руками, — поля нет, и засев его не возвращает.
    ...S, coaxLenFrom: snap.S.coaxLenFrom, wires, nextWireIdx, endpoints, nextEndpointId,
    ...(S.rework ? { rework: { ...S.rework, compId: keep(S.rework.compId) } } : {}),
    branches: S.branches?.filter((b) => live(b.main) && live(b.extra)),
    splices: S.splices?.map((sp) => ({ ...sp, ends: sp.ends.filter((e) => live(e.idx)) })).filter((sp) => sp.ends.length),
    tails: S.tails?.filter((e) => live(e.idx)),
    twist: { ...S.twist, wires: posList(S.twist.wires),
      pairs: S.twist.pairs.flatMap((p) => { const x = posOf(Number(p.a)), y = posOf(Number(p.b)); return x >= 0 && y >= 0 ? [{ ...p, a: String(x), b: String(y) }] : []; }) },
    tin: { ...S.tin, wires: posList(S.tin.wires) },
    hs: { ...S.hs, rows: S.hs.rows.filter((r) => !known.has(r.compId) || idMap.has(r.compId)).map((r) => ({ ...r, compId: keep(r.compId) })) },
    wrap: { ...S.wrap, slots: S.wrap.slots.map((slot) => ({ ...slot, mat: keep(slot.mat) })) },
    seal: { ...S.seal, mat: keep(S.seal.mat) },
    cap: { ...S.cap, tut: keep(S.cap.tut) },
    // Способа сростка в снимке до 16.10 нет — это пайка (засев новой формы — опрессовка гильзой, ему не верим).
    spl: { ...S.spl, tutMat: keep(S.spl.tutMat), method: snap.S.spl?.method ?? "solder",
      ...(S.spl.sleeves ? { sleeves: Object.fromEntries(Object.entries(S.spl.sleeves).map(([key, id]) => [key, keep(id)])) } : {}),
      ...(S.spl.band ? { band: keep(S.spl.band) } : {}) },
    // Наконечники хвостов по проводам: провод ушёл из состава — его выбор тоже.
    ...(S.tailLug?.arts ? { tailLug: { ...S.tailLug, arts: Object.fromEntries(Object.entries(S.tailLug.arts).filter(([idx]) => live(Number(idx)))) } } : {}),
    ...(S.jacketShrink ? { jacketShrink: Object.fromEntries(Object.entries(S.jacketShrink).map(([side, js]) => [side, js ? { ...js, mat: keep(js.mat) } : js])) } : {}),
  };
  const note = added.length || removed.length
    ? `Состав изменился: добавлено ${added.length}, убрано ${removed.length} — проверьте` : "";
  if (snap.S.topology) {
    const material = (ref: import("./tcGenLogic").TopologyMaterial) => "compId" in ref ? { compId: keep(ref.compId) } : { ...ref };
    const valid = (end: import("./tcGenLogic").WireEnd) => wires.some((w) => w.idx === end.idx);
    S = { ...S, topology: { ...snap.S.topology,
      ...(snap.S.topology.ends ? { ends: snap.S.topology.ends.filter((e) => valid(e.end)).map((e) => ({ ...e,
        at: e.at.kind === "lug" ? { ...e.at, material: material(e.at.material) } : e.at })) } : {}),
      ...(snap.S.topology.tubes ? { tubes: snap.S.topology.tubes.filter((t) => {
        const target = t.target;
        return (target.kind === "splice" ? S.splices?.some((s) => s.id === target.spliceId) : valid(target.end)) && (!t.preloadEnd || valid(t.preloadEnd));
      })
        .map((t) => ({ ...t, material: material(t.material) })) } : {}),
    } };
  } else if (S.topology) {
    // A new seed must never opt an old draft into the physical compiler.
    const { topology: _topology, ...legacy } = S;
    S = legacy;
  }
  return { S, terEdits: snap.terEdits, coaxAdd: snap.coaxAdd, note };
}
