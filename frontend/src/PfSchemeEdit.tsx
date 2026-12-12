import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { failureText, techcardsApi, type EtkRoute, type EtkRouteBlock, type ProjectTechcard } from "./api";
import { confirmDrop, pfDirty, pfEditable, pfPayload, pfSaveRoute, type EtkPfListOperation, type PfEditState } from "./EtkPfList";
import type { PfArt } from "./etkPfArt";
import { opNumber, operationTimeSummary, type EtkPfGroup } from "./etkRoute";
import { PfScheme, type PfBlockContext, type PfSchemeGeometry } from "./PfScheme";
import { pfNumbers } from "./pfNumbering";
import { proposePf } from "./pfPropose";
import { mergeBlocks, parsePositive, placeOp, renameBlock, routePayload, routeTotals, setKit, setPerUnit, splitBlock, type Route, type RouteOp } from "./routeLogic";
import { ROUTE_PREFIX, moveProblem, routeRuleProblem, ruleContext, serverNamed, type RuleContext } from "./routeRules";
import "./PfSchemeEdit.css";

/* Правка схемы ПФ прямо на схеме (TC-E T4, макет TC-MOCK 03): та же схема со стрелками. Операцию тянут за «⠿» в другой
   ПФ (на её место среди операций) или на пустое место — новый ПФ, который питает прежний; единственная операция ПФ
   уносит его с собой (ПФ сливается с целевым). Нарушение правила сервера (routeRules.ts — те же правила и слова, что
   при «Сохранить ПФ») видно, пока операцию тащат: красная подсказка над блоком-целью, перенос туда не делается.
   У каждого переноса есть путь с клавиатуры: «⠿» по Enter — меню операции («Перенести в ПФ…», «Выделить в новый ПФ»,
   «Выше» / «Ниже в ПФ»); меню блока «⋯» — переименовать, штук на следующий ПФ (изделие), комплект, разделить после
   операции, объединить с ПФ. Свёрнутые блоки большой схемы: щелчок по блоку — то же меню с операциями блока, их тоже
   тянут. Сохранение — как у списка (EtkPfList): та же ревизия, 422 сервера показывается как есть; «Списком» — правка
   списком (планшет), без потери изменений; выйти с изменениями — только спросив. */

type Op = EtkPfListOperation;
type Target = { key: string | null; at: number };
type Drag = { position: number; from: string; x: number; y: number; target: Target | null; candidate: Route | null; problem: string | null };
type Menu =
  | { kind: "block"; key: string; page: "main" | "rename" | "split" | "merge" | "per"; trigger: HTMLElement | null }
  | { kind: "op"; position: number; page: "main" | "move"; x: number; y: number; trigger: HTMLElement | null };

const MENU_WIDTH = 272;
const HINT_WIDTH = 300;
const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), Math.max(low, high));
const timesText = (value: number) => `×${String(Math.round(value * 1000) / 1000).replace(".", ",")}`;
const sameRoute = (a: Route, b: Route) => JSON.stringify(routePayload(a, true)) === JSON.stringify(routePayload(b, true));

/** Схема правки в виде, который рисует PfScheme: имена — как у сервера, время — по операциям ЭТК (на штуку). */
export function pfSchemeRoute(route: Route, list: readonly Op[], batch: number): EtkRoute {
  const ops: RouteOp[] = list.map((operation, index) => {
    const time = operationTimeSummary(operation, batch);
    return { position: index + 1, key: String(index + 1), type: "", code: "", label: "", minutes: time.minutes, unknownTime: time.unknown };
  });
  const totals = routeTotals(route, ops, batch);
  return {
    source: "manual",
    final: route.blocks.find((block) => block.final)?.key ?? "",
    blocks: route.blocks.map((block): EtkRouteBlock => {
      const total = totals.get(block.key);
      return {
        key: block.key, name: block.name, ops: [...block.ops], final: block.final, components: block.components,
        outputs: 1, inputs: total?.inputs ?? 0, minutes: total?.minutes ?? 0, unit_minutes: total?.unit ?? 0,
        rolled_minutes: total?.rolled ?? 0, rolled_ops: total?.opCount ?? block.ops.length,
        ...(total?.unknownOperations ? { unknown_operations: total.unknownOperations } : {}),
        ...(total?.rolledUnknownOperations ? { rolled_unknown_operations: total.rolledUnknownOperations } : {}),
        ...(block.kit ? { kit: true } : {}),
      };
    }),
    edges: route.edges.map((edge) => ({ ...edge })),
  };
}

/** Куда ляжет операция: в ПФ `to` на место `at` (место — среди операций ПФ вместе с ней) или в новый ПФ (`to` = null).
 *  Ничего не меняется (бросили на своё же место, единственную операцию — «в новый ПФ») — null. */
export function pfMoveCandidate(route: Route, position: number, to: string | null, at: number): Route | null {
  const own = route.blocks.find((block) => block.ops.includes(position));
  if (!own) return null;
  if (to === null) return own.ops.length < 2 ? null : placeOp(route, position, null);
  const place = own.key === to && own.ops.indexOf(position) < at ? at - 1 : at;
  const next = placeOp(route, position, to, place);
  return sameRoute(next, route) ? null : next;
}

export interface PfSchemeEditProps<T extends Op> {
  card: ProjectTechcard;
  list: T[];
  batch: number;
  title: (operation: T) => string;
  opNote?: (operation: T) => string;
  art?: (group: EtkPfGroup, inputs: string[]) => PfArt | null;
  initial: PfEditState;
  /** Версия карточки, с которой начата правка (сохраняется против неё: сервер не даст записать поверх новой). */
  baseVersion?: number;
  /** Сохранять нельзя (правка устарела) — почему. */
  blocked?: string | null;
  zoomKey?: string;
  /** Каждая правка — наверх. */
  onDraft?: (state: PfEditState) => void;
  onSaved: (updated: ProjectTechcard) => void;
  /** Отмена или после сохранения — назад к схеме для чтения. */
  onClose: () => void;
  /** «Списком» — правка списком (планшет). */
  onList: (state: PfEditState) => void;
}

export function PfSchemeEdit<T extends Op>({ card, list, batch, title, opNote, art, initial, baseVersion, blocked = null, zoomKey, onDraft, onSaved, onClose, onList }: PfSchemeEditProps<T>) {
  const [state, setState] = useState<PfEditState>(initial);
  const [history, setHistory] = useState<PfEditState[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [drag, setDrag] = useState<Drag | null>(null);
  const [menu, setMenu] = useState<Menu | null>(null);
  const anchor = useRef<HTMLSpanElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  // Высота открытого меню — с экрана: длинное меню ставится так, чтобы целиком влезть в окно листа.
  const [menuHigh, setMenuHigh] = useState(0);
  const compactRef = useRef(false);
  const pointer = useRef<{ id: number; position: number; from: string; sx: number; sy: number; started: boolean } | null>(null);
  const dragRef = useRef<Drag | null>(null);
  dragRef.current = drag;
  const suppressClick = useRef(false);

  const context: RuleContext = useMemo(() => ruleContext(card.document), [card.document]);
  const saved = useMemo(() => pfEditable(card.document), [card.document]);
  const forServer = (value: PfEditState) => pfSaveRoute(value.draft, value.base ?? saved, value.renamed);
  const current = useMemo(() => pfSaveRoute(state.draft, state.base ?? saved, state.renamed), [state, saved]);
  const problem = routeRuleProblem(current, context);
  const named = useMemo(() => serverNamed(current, context), [current, context]);
  const scheme = useMemo(() => pfSchemeRoute(named, list, batch), [named, list, batch]);
  const numbers = useMemo(() => pfNumbers(named), [named]);
  const byKey = useMemo(() => new Map(named.blocks.map((block) => [block.key, block])), [named]);
  const dirty = pfDirty(state, card.document);
  const label = (key: string) => `ПФ ${numbers.get(key) ?? ""}`;
  const opLabel = (position: number) => {
    const operation = list[position - 1];
    return `${opNumber(operation?.position || position)} ${operation ? title(operation) : ""}`.trim();
  };

  // Уйти со страницы с несохранённой правкой — браузер спросит.
  useEffect(() => {
    if (!dirty) return undefined;
    const ask = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [dirty]);

  function apply(next: PfEditState, note = "") {
    setHistory((items) => [...items, state]);
    setState(next);
    onDraft?.(next);
    setError("");
    setInfo(note);
  }
  const applyRoute = (draft: Route, renamed = state.renamed) => apply({ ...state, draft, renamed });
  /** Что сломает правка (текст сервера) или null. */
  const breaks = (draft: Route, renamed = state.renamed) => moveProblem(current, forServer({ ...state, draft, renamed }), context);

  function undo() {
    const previous = history[history.length - 1];
    if (!previous) return;
    setHistory(history.slice(0, -1));
    setState(previous);
    onDraft?.(previous);
    setInfo("");
  }

  function cancel() {
    if (dirty && !confirmDrop()) return;
    onClose();
  }

  async function save() {
    if (busy || problem || blocked) return;
    setBusy(true); setError("");
    try {
      const updated = await techcardsApi.saveRoute(card.id, baseVersion ?? card.version, pfPayload(state.draft, state.base ?? saved, state.renamed));
      onSaved(updated);
      onClose();
    } catch (reason) {
      setError(failureText(reason, "ПФ не сохранены"));
    } finally { setBusy(false); }
  }

  async function propose() {
    if (busy) return;
    setBusy(true); setError(""); setInfo("");
    try {
      const proposal = await proposePf(card.id);
      if (proposal.same || !proposal.route.blocks.length) setInfo("Разбивка уже по ПФ");
      else apply({ draft: proposal.route, base: proposal.route, renamed: [] }, "Предложена разбивка по этапам генератора — проверьте и сохраните");
    } catch (reason) {
      setError(failureText(reason, "Разбивка на ПФ не предложена"));
    } finally { setBusy(false); }
  }

  /* ── Перетаскивание ── */

  const canvasRect = () => anchor.current?.parentElement?.getBoundingClientRect() ?? null;

  function hit(clientX: number, clientY: number): Target | null {
    const element = typeof document.elementFromPoint === "function" ? document.elementFromPoint(clientX, clientY) as HTMLElement | null : null;
    const canvas = anchor.current?.closest(".pfs-canvas");
    if (!element || !canvas || !canvas.contains(element) || element.closest(".pfe-menu")) return null;
    const block = element.closest<HTMLElement>("[data-pf]");
    if (!block) return { key: null, at: 0 };
    const key = block.dataset.pf ?? "";
    const row = element.closest<HTMLElement>("[data-pfe-at]");
    if (row && block.contains(row)) {
      const rect = row.getBoundingClientRect();
      return { key, at: Number(row.dataset.pfeAt) + (clientY > rect.top + rect.height / 2 ? 1 : 0) };
    }
    return { key, at: state.draft.blocks.find((item) => item.key === key)?.ops.length ?? 0 };
  }

  function track(clientX: number, clientY: number, position: number, from: string) {
    const target = hit(clientX, clientY);
    const candidate = target ? pfMoveCandidate(state.draft, position, target.key, target.at) : null;
    const rect = canvasRect();
    setDrag({ position, from, x: clientX - (rect?.left ?? 0), y: clientY - (rect?.top ?? 0), target, candidate, problem: candidate ? breaks(candidate) : null });
  }

  function finish(commit: boolean) {
    const now = dragRef.current;
    pointer.current = null;
    setDrag(null);
    window.setTimeout(() => { suppressClick.current = false; }, 0);
    if (!commit || !now) return;
    if (now.problem) { setInfo(""); setError(`Не перенесено — ${now.problem}`); return; }
    if (now.candidate) applyRoute(now.candidate);
  }

  // Слушатели окна на время жеста: схема перерисовывается под рукой (номера ПФ, раскладка), сама ручка может уйти.
  useEffect(() => {
    if (!pointer.current) return undefined;
    const move = (event: PointerEvent) => {
      const session = pointer.current;
      if (!session || event.pointerId !== session.id) return;
      if (!session.started && Math.hypot(event.clientX - session.sx, event.clientY - session.sy) < 5) return;
      session.started = true;
      setMenu(null);
      track(event.clientX, event.clientY, session.position, session.from);
    };
    const up = (event: PointerEvent) => {
      const session = pointer.current;
      if (!session || event.pointerId !== session.id) return;
      if (session.started) suppressClick.current = true;
      finish(session.started);
    };
    // Esc во время переноса отменяет только перенос: окно листа (PageWindow) слушает Esc на document в фазе захвата —
    // этот слушатель на window в той же фазе срабатывает раньше и гасит клавишу.
    const key = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || !pointer.current) return;
      event.preventDefault(); event.stopPropagation();
      finish(false);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
    window.addEventListener("keydown", key, true);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      window.removeEventListener("keydown", key, true);
    };
  });

  const [, rerender] = useState(0);
  function grab(event: ReactPointerEvent<HTMLElement>, position: number, from: string) {
    event.stopPropagation();
    if (event.button !== 0 || busy) return;
    event.preventDefault();
    pointer.current = { id: event.pointerId, position, from, sx: event.clientX, sy: event.clientY, started: false };
    rerender((value) => value + 1);
  }

  /* ── Меню ── */

  const menuId = menu ? `${menu.kind}:${menu.kind === "block" ? menu.key : menu.position}:${menu.page}` : "";
  useEffect(() => {
    if (!menuId) return;
    menuRef.current?.querySelector<HTMLElement>("input, [role^='menuitem']:not(:disabled)")?.focus();
  }, [menuId]);

  // Esc при открытом меню закрывает меню, а не окно листа (та же фаза захвата, что у PageWindow, но раньше).
  useEffect(() => {
    if (!menuId) return undefined;
    const key = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || pointer.current || event.isComposing) return;
      event.preventDefault(); event.stopPropagation();
      closeMenu();
    };
    window.addEventListener("keydown", key, true);
    return () => window.removeEventListener("keydown", key, true);
  });

  useLayoutEffect(() => {
    const high = menuRef.current?.offsetHeight ?? 0;
    if (Math.abs(high - menuHigh) > 2) setMenuHigh(high);
  });

  function closeMenu() {
    const trigger = menu?.trigger;
    setMenu(null);
    if (trigger?.isConnected) trigger.focus();
  }

  function menuKeys(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeMenu(); return; }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const items = [...(menuRef.current?.querySelectorAll<HTMLElement>("[role^='menuitem']:not(:disabled)") ?? [])];
    if (!items.length) return;
    event.preventDefault();
    const at = items.indexOf(document.activeElement as HTMLElement);
    items[(at + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
  }

  function openOpMenu(event: { currentTarget: HTMLElement }, position: number) {
    if (suppressClick.current) { suppressClick.current = false; return; }
    const rect = canvasRect();
    const own = event.currentTarget.getBoundingClientRect();
    setMenu({ kind: "op", position, page: "main", x: own.right - (rect?.left ?? 0) + 4, y: own.top - (rect?.top ?? 0), trigger: event.currentTarget });
  }

  const openBlockMenu = (key: string, page: "main" | "rename" = "main", trigger: HTMLElement | null = null) => setMenu({ kind: "block", key, page, trigger });

  /** Пункт меню: правка, которая ломает правило сервера, недоступна — и сказано почему. */
  /** `keep` — пункт ведёт на подстраницу меню, меню не закрывается. */
  function item(text: ReactNode, run: (() => void) | null, why: string | null = null, extra: { aria?: string; side?: ReactNode; checked?: boolean; keep?: boolean } = {}) {
    const blocked = Boolean(why) || !run;
    return <>
      <button type="button" role={extra.checked === undefined ? "menuitem" : "menuitemcheckbox"} aria-checked={extra.checked}
        aria-label={extra.aria} disabled={blocked}
        onClick={() => { if (!run || why) return; run(); if (!extra.keep) setMenu(null); }}>
        <span>{text}</span>{extra.side !== undefined && <span className="pfe-side">{extra.side}</span>}
      </button>
      {why && <small className="pfe-why">{why}</small>}
    </>;
  }

  function opMenuBody(position: number, page: "main" | "move") {
    const own = state.draft.blocks.find((block) => block.ops.includes(position));
    if (!own) return null;
    const at = own.ops.indexOf(position);
    const head = <div className="pfe-menu-head">{opLabel(position)}<small>{label(own.key)}</small></div>;
    if (page === "move") {
      const others = named.blocks.filter((block) => block.key !== own.key).sort((a, b) => (numbers.get(a.key) ?? 0) - (numbers.get(b.key) ?? 0));
      return <>{head}
        <button type="button" role="menuitem" className="pfe-back" onClick={() => setMenu({ ...(menu as Extract<Menu, { kind: "op" }>), page: "main" })}>← Назад</button>
        {others.map((block) => {
          const candidate = pfMoveCandidate(state.draft, position, block.key, block.ops.length);
          return <div key={block.key}>{item(<><b className="pfe-no">{label(block.key)}</b> {block.name}</>, candidate ? () => applyRoute(candidate) : null, candidate ? breaks(candidate) : null)}</div>;
        })}
      </>;
    }
    const alone = own.ops.length < 2 ? null : pfMoveCandidate(state.draft, position, null, 0);
    const up = at > 0 ? pfMoveCandidate(state.draft, position, own.key, at - 1) : null;
    const down = at < own.ops.length - 1 ? pfMoveCandidate(state.draft, position, own.key, at + 2) : null;
    return <>{head}
      {item("Перенести в ПФ…", () => setMenu({ ...(menu as Extract<Menu, { kind: "op" }>), page: "move" }), null, { keep: true })}
      {item("Выделить в новый ПФ", alone ? () => applyRoute(alone) : null, alone ? breaks(alone) : null)}
      {item("Выше в ПФ", up ? () => applyRoute(up) : null, up ? breaks(up) : null)}
      {item("Ниже в ПФ", down ? () => applyRoute(down) : null, down ? breaks(down) : null)}
    </>;
  }

  /** Подпись множителя: на ПФ M или на изделие — так же, как подпись блока на схеме для чтения. */
  const perWhere = (to: string) => (byKey.get(to)?.final ? "изделие" : label(to));

  function blockMenuBody(key: string, page: string) {
    const block = byKey.get(key);
    const raw = state.draft.blocks.find((item) => item.key === key);
    if (!block || !raw) return null;
    const head = <div className="pfe-menu-head"><b className="pfe-no">{label(key)}</b> {block.name}</div>;
    const back = <button type="button" role="menuitem" className="pfe-back" onClick={() => setMenu({ kind: "block", key, page: "main", trigger: menu?.trigger ?? null })}>← Назад</button>;
    const out = state.draft.edges.filter((edge) => edge.from === key);
    const sources = state.draft.edges.filter((edge) => edge.to === key).map((edge) => edge.from);
    if (page === "rename") {
      return <>{head}<form className="pfe-form" onSubmit={(event) => {
        event.preventDefault();
        const name = String(new FormData(event.currentTarget).get("name") ?? "").trim();
        // «Готово» без правки: имя, которое даёт сервер, своим не становится (иначе оно застынет при новом составе).
        if (!raw.name.trim() && name === block.name) { closeMenu(); return; }
        if (name === raw.name.trim()) { closeMenu(); return; }
        const renamed = name ? [...new Set([...state.renamed, key])] : state.renamed.filter((item) => item !== key);
        apply({ ...state, draft: renameBlock(state.draft, key, name), renamed });
        closeMenu();
      }}>
        <label>Название {label(key)}<input name="name" defaultValue={raw.name.trim() || block.name} autoComplete="off" /></label>
        <small>Пусто — по продукту последней операции</small>
        <div className="pfe-form-actions"><button type="submit" className="primary small">Готово</button>
          <button type="button" className="secondary small" onClick={closeMenu}>Отмена</button></div>
      </form></>;
    }
    if (page === "per") {
      return <>{head}<form className="pfe-form" onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        let next = state.draft;
        for (const edge of out) {
          const value = parsePositive(String(form.get(`per:${edge.to}`) ?? ""));
          if (value == null) { setError("Штук — число больше нуля"); return; }
          if (value !== edge.per_unit) next = setPerUnit(next, key, edge.to, value);
        }
        if (next !== state.draft) applyRoute(next);
        closeMenu();
      }}>
        <small>Сколько штук {label(key)} берёт следующий ПФ на одну свою штуку</small>
        {out.map((edge) => <label key={edge.to} className="pfe-per-row">
          <span>× <input name={`per:${edge.to}`} inputMode="decimal" defaultValue={String(edge.per_unit).replace(".", ",")} autoComplete="off"
            aria-label={`Штук ${label(key)} на ${perWhere(edge.to) === "изделие" ? "одно изделие" : `одну штуку ${perWhere(edge.to)}`}`} /></span>
          <span>на {perWhere(edge.to)}</span></label>)}
        <div className="pfe-form-actions"><button type="submit" className="primary small">Готово</button>
          <button type="button" className="secondary small" onClick={closeMenu}>Отмена</button></div>
      </form></>;
    }
    if (page === "split") {
      return <>{head}{back}
        {raw.ops.slice(0, -1).map((position) => {
          const next = splitBlock(state.draft, key, position, true);
          return <div key={position}>{item(`после ${opLabel(position)}`, () => applyRoute(next), breaks(next))}</div>;
        })}
      </>;
    }
    if (page === "merge") {
      const partners = [...new Set([...out.map((edge) => edge.to), ...sources])];
      return <>{head}{back}
        {partners.map((other) => {
          const next = out.some((edge) => edge.to === other) ? mergeBlocks(state.draft, key, other, true) : mergeBlocks(state.draft, other, key, true);
          return <div key={other}>{item(<><b className="pfe-no">{label(other)}</b> {byKey.get(other)?.name}</>, () => applyRoute(next), breaks(next))}</div>;
        })}
      </>;
    }
    const merge = out.length + sources.length > 0;
    return <>{head}
      {item("Переименовать", () => openBlockMenu(key, "rename", menu?.trigger ?? null), null, { side: block.name, keep: true })}
      {out.length > 0 && item("Множитель…", () => setMenu({ kind: "block", key, page: "per", trigger: menu?.trigger ?? null }), null,
        { keep: true, side: out.map((edge) => `${timesText(edge.per_unit)} на ${perWhere(edge.to)}`).join(", ") })}
      {!raw.final && item("Комплект", () => applyRoute(setKit(state.draft, key, !raw.kit)), null, { side: raw.kit ? "да" : "нет", checked: Boolean(raw.kit) })}
      {raw.ops.length > 1 && item("Разделить после операции…", () => setMenu({ kind: "block", key, page: "split", trigger: menu?.trigger ?? null }), null, { keep: true })}
      {merge && item("Объединить с ПФ…", () => setMenu({ kind: "block", key, page: "merge", trigger: menu?.trigger ?? null }), null, { keep: true })}
      {compactRef.current && <>
        <div className="pfe-menu-sub">Операции — тяните в другой ПФ или откройте меню</div>
        <ol className="pfe-ops pfe-menu-ops">{raw.ops.map((position) => <li key={position}>
          <button type="button" className="pfe-grip" aria-label={`Операция ${opLabel(position)}: перенести`} title="Тяните в другой ПФ или на пустое место; Enter — меню операции"
            onPointerDown={(event) => grab(event, position, key)} onClick={(event) => openOpMenu(event, position)}>⠿</button>
          <span className="pfs-oname" title={opLabel(position)}>{opLabel(position)}</span>
        </li>)}</ol>
      </>}
    </>;
  }

  /* ── Слои схемы ── */

  const renderOps = (block: PfBlockContext<T>) => {
    const raw = state.draft.blocks.find((item) => item.key === block.key);
    if (!raw) return null;
    const out = state.draft.edges.filter((edge) => edge.from === block.key);
    const on = drag?.target?.key === block.key && drag.candidate ? drag.target.at : null;
    return <>
      <div className="pfe-brow" onClick={(event) => event.stopPropagation()}>
        {raw.kit && <span>комплект</span>}
        {raw.final && <span>изделие</span>}
        {out.map((edge) => <label key={edge.to} className="pfe-per" title={`Сколько штук ${label(block.key)} берёт ${perWhere(edge.to) === "изделие" ? "изделие" : perWhere(edge.to)} на одну свою штуку`}>
          ×<input key={`${edge.to}:${edge.per_unit}`} inputMode="decimal" defaultValue={String(edge.per_unit).replace(".", ",")}
            aria-label={`Штук ${label(block.key)} на ${perWhere(edge.to) === "изделие" ? "одно изделие" : `одну штуку ${perWhere(edge.to)}`}`}
            onKeyDown={(event) => { if (event.key === "Enter") event.currentTarget.blur(); if (event.key === "Escape") { event.currentTarget.value = String(edge.per_unit).replace(".", ","); event.currentTarget.blur(); } }}
            onBlur={(event) => {
              const value = parsePositive(event.currentTarget.value);
              if (value == null) { event.currentTarget.value = String(edge.per_unit).replace(".", ","); setError("Штук — число больше нуля"); return; }
              if (value !== edge.per_unit) applyRoute(setPerUnit(state.draft, block.key, edge.to, value));
            }} /> на {perWhere(edge.to)}
        </label>)}
        <span className="pfe-tools">
        <button type="button" className="pfe-icon" aria-label={`Переименовать ${label(block.key)}`} title="Переименовать"
          onClick={(event) => openBlockMenu(block.key, "rename", event.currentTarget)}>✎</button>
        <button type="button" className="pfe-icon" aria-label={`Меню ${label(block.key)}`} aria-haspopup="menu" title="Переименовать, штук, комплект, разделить, объединить"
          onClick={(event) => openBlockMenu(block.key, "main", event.currentTarget)}>⋯</button>
        </span>
      </div>
      <ol className="pfs-bops pfe-ops" aria-label={`Операции ${label(block.key)}`}>
        {raw.ops.map((position, at) => <li key={position} data-pfe-at={at}
          className={[drag?.position === position ? "pfe-moving" : "", on === at ? "pfe-before" : "", on === raw.ops.length && at === raw.ops.length - 1 ? "pfe-after" : ""].filter(Boolean).join(" ") || undefined}>
          <button type="button" className="pfe-grip" aria-label={`Операция ${opLabel(position)}: перенести`} aria-haspopup="menu"
            title="Тяните в другой ПФ или на пустое место; Enter — меню операции"
            onPointerDown={(event) => grab(event, position, block.key)} onClick={(event) => { event.stopPropagation(); openOpMenu(event, position); }}>⠿</button>
          <span className="pfs-ono">{opNumber(list[position - 1]?.position || position)}</span>
          <span className="pfs-oname" title={[list[position - 1] ? title(list[position - 1]) : "", list[position - 1] && opNote ? opNote(list[position - 1]) : ""].filter(Boolean).join(" · ")}>
            {list[position - 1] ? title(list[position - 1]) : ""}</span>
        </li>)}
      </ol>
    </>;
  };

  const blockClassName = (block: PfBlockContext<T>) => {
    if (drag?.target?.key === block.key) return drag.problem ? "pfe-bad" : drag.candidate ? "pfe-ok" : undefined;
    return drag?.from === block.key ? "pfe-from" : undefined;
  };

  const overlay = (geometry: PfSchemeGeometry) => {
    compactRef.current = geometry.compact;
    const parts: ReactNode[] = [<span key="anchor" ref={anchor} className="pfe-anchor" aria-hidden="true" />];
    if (drag) {
      const operation = list[drag.position - 1];
      // У правого края окна подпись — слева от руки.
      parts.push(<div key="ghost" className={`pfe-ghost${drag.problem ? " bad" : ""}${drag.x > geometry.view.width - 280 ? " flip" : ""}`} style={{ left: drag.x, top: drag.y }} aria-hidden="true">
        ⠿ {opNumber(operation?.position || drag.position)} {operation ? title(operation) : ""}{drag.problem ? " ⦸" : ""}</div>);
      const from = label(drag.from);
      const alone = (state.draft.blocks.find((block) => block.key === drag.from)?.ops.length ?? 0) < 2;
      const final = geometry.rect(named.blocks.find((block) => block.final)?.key ?? "");
      const zone = { width: 220, height: 56 };
      const left = clamp(final ? final.x + final.width - zone.width : geometry.view.width - zone.width - 16, 8, geometry.view.width - zone.width - 8);
      const top = clamp(final ? final.y + final.height + 14 : geometry.view.height - zone.height - 56, 8, geometry.view.height - zone.height - 48);
      parts.push(<div key="new" data-pfe-new="" className={`pfe-new${drag.target && drag.target.key === null ? (drag.problem ? " bad" : " on") : ""}`}
        style={{ left, top, width: zone.width, minHeight: zone.height }}>
        {alone ? `${from} уже из одной операции` : <>сюда — новый ПФ<br />он пойдёт в {from}</>}
      </div>);
      if (drag.problem && drag.target) {
        const rect = drag.target.key ? geometry.rect(drag.target.key) : { x: drag.x - HINT_WIDTH / 2, y: drag.y - 16, width: HINT_WIDTH, height: 0 };
        if (rect) {
          // Над блоком-целью (макет 03); не помещается — под ним, сбоку или у верхнего края окна.
          const { width: vw, height: vh } = geometry.view;
          const need = 84;
          const x = clamp(rect.x, 8, vw - HINT_WIDTH - 8);
          const place = rect.y - 8 >= need ? { left: x, bottom: vh - rect.y + 8 }
            : vh - rect.y - rect.height - 8 >= need ? { left: x, top: rect.y + rect.height + 8 }
            : rect.x - 8 >= HINT_WIDTH + 8 ? { left: rect.x - HINT_WIDTH - 8, top: clamp(rect.y, 8, vh - need) }
            : vw - rect.x - rect.width >= HINT_WIDTH + 16 ? { left: rect.x + rect.width + 8, top: clamp(rect.y, 8, vh - need) }
            : { left: x, top: 8 };
          parts.push(<div key="hint" className="pfe-hint" role="alert" style={{ ...place, width: HINT_WIDTH }}>
            <b>Сюда нельзя</b><span>{drag.problem}</span></div>);
        }
      }
    }
    if (menu && !drag) {
      let left = 8, top = 8;
      // Меню — fixed, в координатах экрана: окно схемы (overflow: hidden) его не режет, длинное меню не листается внутри
      // него. Границы — окно листа (PageWindow), нет окна — экран.
      const origin = anchor.current?.getBoundingClientRect();
      const frame = anchor.current?.closest(".page-window")?.getBoundingClientRect();
      const bounds = {
        left: Math.max(0, frame?.left ?? 0), top: Math.max(0, frame?.top ?? 0),
        right: Math.min(window.innerWidth, frame && frame.width > 0 ? frame.right : window.innerWidth),
        bottom: Math.min(window.innerHeight, frame && frame.height > 0 ? frame.bottom : window.innerHeight),
      };
      if (menu.kind === "block") {
        const rect = geometry.rect(menu.key);
        if (rect) {
          left = rect.x + rect.width + 8 + MENU_WIDTH <= geometry.view.width - 8 ? rect.x + rect.width + 8 : rect.x - MENU_WIDTH - 8;
          top = rect.y;
        }
      } else { left = menu.x; top = menu.y; if (left + MENU_WIDTH > geometry.view.width - 8) left = menu.x - MENU_WIDTH - 40; }
      left += origin?.left ?? 0; top += origin?.top ?? 0;
      const room = Math.max(120, bounds.bottom - bounds.top - 16);
      const body = menu.kind === "op" ? opMenuBody(menu.position, menu.page) : blockMenuBody(menu.key, menu.page);
      parts.push(<div key="menu" ref={menuRef} className="pfe-menu" role="menu" aria-label={menu.kind === "op" ? `Операция ${opLabel(menu.position)}` : `Меню ${label(menu.key)}`}
        style={{ left: clamp(left, bounds.left + 8, bounds.right - MENU_WIDTH - 8), top: clamp(top, bounds.top + 8, bounds.bottom - 8 - Math.min(menuHigh, room)),
          width: MENU_WIDTH, maxHeight: room }}
        onKeyDown={menuKeys} onPointerDown={(event) => event.stopPropagation()}>
        <button type="button" className="pfe-menu-x" aria-label="Закрыть меню" onClick={closeMenu}>×</button>
        {body}
      </div>);
    }
    return parts;
  };

  const lead = <span className="pfe-lead"><span className="pfe-chip">Правка схемы</span>
    <span className="pfe-tip">Перетащите операцию в другой блок или на пустое место — новый ПФ</span></span>;
  const actions = <>
    {history.length > 0 && <span className="pfe-count">изменений: <b>{history.length}</b></span>}
    <button type="button" className="secondary small" disabled={!history.length || busy} onClick={undo}>↶ Вернуть</button>
    <button type="button" className="secondary small" disabled={busy} onClick={() => void propose()} title="Разбивка по этапам генератора — без сохранения">Разложить заново</button>
    <button type="button" className="secondary small" disabled={busy} onClick={() => onList(state)} title="Правка списком — для планшета">Списком</button>
  </>;

  return <section className="pfe" aria-label="Правка схемы ПФ">
    <PfScheme route={scheme} list={list} batch={batch} title={title} opNote={opNote} art={art} summary={false} lead={lead} actions={actions}
      zoomKey={zoomKey} selected={null} onSelect={(key) => { if (pointer.current) return; if (key && compactRef.current) openBlockMenu(key); else if (!key) setMenu(null); }}
      renderOps={renderOps} blockClassName={blockClassName} overlay={overlay} />
    <div className="pfe-foot">
      <div className="pfe-foot-text">
        {problem ? <span className="warning-inline" role="status" title={`${ROUTE_PREFIX}: ${problem}`}>{ROUTE_PREFIX}: {problem}</span>
          : info ? <span role="status">{info}</span>
          : <span>{card.status === "Выдана" ? `Сохранение даст ревизию ${card.revision + 1}` : "Черновик ЭТК — сохранится без новой ревизии"}</span>}
        {error && <span className="error-banner" role="alert" title={error}>{error}</span>}
      </div>
      <button type="button" className="secondary" disabled={busy} onClick={cancel}>Отмена</button>
      <button type="button" className="primary" disabled={busy || Boolean(problem) || Boolean(blocked)} title={blocked ?? undefined} onClick={() => void save()}>Сохранить схему</button>
    </div>
  </section>;
}
