import { useEffect, useRef, useState } from "react";
import type { EtkRoute, ProjectTechcard } from "./api";
import { EtkPfList, pfDirty, pfEditable, type EtkPfListOperation, type PfEditState } from "./EtkPfList";
import type { PfArt } from "./etkPfArt";
import { operationKeyOf } from "./etkPrint";
import type { EtkPfGroup } from "./etkRoute";
import { EtkRouteDiagram } from "./EtkRouteDiagram";
import { useFormDraft } from "./formDrafts";
import type { PfBlockProgress } from "./PfScheme";
import { PfSchemeEdit } from "./PfSchemeEdit";
import type { Route } from "./routeLogic";
import { formatServerClock } from "./serverTime";

/* Вкладка «Схема ПФ» листа ТК: схема для чтения (PfScheme через EtkRouteDiagram) или её правка по «Править схему» —
   на самой схеме (PfSchemeEdit, TC-E T4) или списком (EtkPfList, «Списком» — планшет), пока её не сохранят или не
   отменят. Правка переходит между схемой и списком без потерь. Несохранённая правка — черновик оболочки (formDrafts:
   по пользователю, только память вкладки, «Выйти» стирает): лист ТК закрыли и открыли снова — правка на месте, со
   строкой «Продолжена несохранённая правка от …». Правка помнит версию карточки, с которой начата: карточка за это
   время изменилась (эскиз, «Править операцию», пересборка) — правка устарела, сохранить её поверх нельзя; её можно
   отбросить или перенести на новую версию, если все её операции на месте. Ход производства (T3a) — через `progress`. */

type Session = {
  mode: "scheme" | "list";
  state: PfEditState;
  /** Версия и ревизия карточки, с которых начата правка, и ключи её операций по порядку. */
  baseVersion: number;
  baseRevision: number;
  keys: string[];
  /** Последняя правка, мс. */
  at: number;
};

/** Ключи операций ЭТК по порядку (как `project_cards.operation_key`); повторы — с номером повтора. */
export function pfOperationKeys(document: ProjectTechcard["document"]): string[] {
  const list = Array.isArray(document?.operations) ? document.operations as Array<Record<string, unknown>> : [];
  const seen = new Map<string, number>();
  return list.map((operation) => {
    const key = operationKeyOf(operation && typeof operation === "object" ? operation : {});
    const count = (seen.get(key) ?? 0) + 1;
    seen.set(key, count);
    return `${key}#${count}`;
  });
}

/** Правку — на новую версию карточки: те же операции (могли переставить) — номера операций переводятся; операций
 *  стало больше или какой-то нет — null (только отбросить). */
export function pfRebase(state: PfEditState, before: readonly string[], after: readonly string[]): PfEditState | null {
  if (before.length !== after.length) return null;
  const place = new Map(after.map((key, index) => [key, index + 1]));
  const moved = new Map<number, number>();
  for (let index = 0; index < before.length; index += 1) {
    const to = place.get(before[index]);
    if (!to) return null;
    moved.set(index + 1, to);
  }
  const shift = (route: Route): Route => ({ ...route, blocks: route.blocks.map((block) => ({ ...block, ops: block.ops.map((position) => moved.get(position) ?? position) })) });
  return { draft: shift(state.draft), base: state.base ? shift(state.base) : null, renamed: state.renamed };
}

const timeOf = (ms: number) => formatServerClock(new Date(ms));

export interface EtkPfSchemeHostProps<T extends EtkPfListOperation> {
  card: ProjectTechcard;
  route: EtkRoute;
  list: T[];
  /** Тираж ЭТК, шт. */
  batch: number;
  /** 1-based позиция открытой операции. */
  current: number;
  /** Открыть операцию со схемы (1-based позиция). */
  onPick: (position: number) => void;
  /** Название операции в блоке схемы (своё, из генератора). */
  title: (operation: T) => string;
  opNote?: (operation: T) => string;
  art: (group: EtkPfGroup, inputs: string[]) => PfArt | null;
  onOpenPf?: (key: string) => void;
  taskHref?: (key: string) => string | null;
  /** Право править схему: кнопка «Править схему». */
  canEdit: boolean;
  /** Правка началась (лист ТК закрывает своё). */
  onEditStart?: () => void;
  onRouteSaved: (updated: ProjectTechcard) => void;
  /** Есть несохранённая правка схемы — окно листа спросит при закрытии. */
  onDirty?: (dirty: boolean) => void;
  /** Операция из списка правки (0-based индекс). */
  onListPick: (index: number) => void;
  /** Название и вторая строка операции в списке правки. */
  listTitle: (operation: T) => string;
  listSub: (operation: T) => string;
  /** Ход производства по ключу блока (T3a). */
  progress?: Readonly<Record<string, PfBlockProgress>>;
  /** Итог хода («Задание ПЗ-0003: сделано 2 из 6 ПФ · …») — в шапке схемы, рядом с итогом «6 ПФ · 16 операций …». */
  headNote?: string;
}

export function EtkPfSchemeHost<T extends EtkPfListOperation>({ card, route, list, batch, current, onPick, title, opNote, art, onOpenPf, taskHref,
  canEdit, onEditStart, onRouteSaved, onDirty, onListPick, listTitle, listSub, progress, headNote }: EtkPfSchemeHostProps<T>) {
  const memory = useFormDraft<Session>(`pf-scheme:${card.id}`);
  const [session, setSession] = useState<Session | null>(() => (canEdit ? memory.initial ?? null : null));
  const [resumed, setResumed] = useState<number | null>(() => (canEdit && memory.initial ? memory.initial.at : null));
  // Новый экземпляр редактора (перенос на новую версию, отказ от продолженной правки).
  const [epoch, setEpoch] = useState(0);
  const live = useRef(session);
  const [dirty, setDirty] = useState(false);
  const stale = session != null && session.baseVersion !== card.version;

  const remember = (next: Session | null) => {
    live.current = next;
    memory.save(next);
    setSession(next);
    setDirty(next ? next.baseVersion !== card.version || pfDirty(next.state, card.document) : false);
  };
  // Каждая правка — в черновик (редактор держит своё состояние; хост помнит и знает, есть ли несохранённое).
  const keep = (mode: Session["mode"]) => (state: PfEditState) => {
    if (!live.current) return;
    const next = { ...live.current, mode, state, at: Date.now() };
    live.current = next;
    memory.save(next);
    setDirty(next.baseVersion !== card.version || pfDirty(state, card.document));
  };
  const close = () => { setResumed(null); remember(null); };

  useEffect(() => {
    if (session) setDirty(stale || pfDirty(live.current?.state ?? session.state, card.document));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [card.version]);
  const report = useRef(onDirty);
  report.current = onDirty;
  useEffect(() => { report.current?.(dirty); }, [dirty]);
  useEffect(() => () => { report.current?.(false); }, []);

  function start() {
    const draft = pfEditable(card.document);
    if (!draft) return;
    onEditStart?.();
    remember({ mode: "scheme", state: { draft, base: null, renamed: [] }, baseVersion: card.version, baseRevision: card.revision, keys: pfOperationKeys(card.document), at: Date.now() });
  }

  if (session) {
    const now = live.current ?? session;
    const rebased = stale ? pfRebase(now.state, now.keys, pfOperationKeys(card.document)) : null;
    const change = now.baseRevision !== card.revision ? `ред. ${now.baseRevision} → ${card.revision}` : `версия ${now.baseVersion} → ${card.version}`;
    const notices = <>
      {stale && <div className="pfe-note warn" role="alert">
        <span>Карточка изменилась ({change}), правка схемы устарела{rebased ? "" : " — её операции уже не те, перенести нельзя"}</span>
        <button type="button" className="secondary small" onClick={close}>Отбросить правку</button>
        {rebased && <button type="button" className="secondary small" onClick={() => {
          remember({ ...now, state: rebased, baseVersion: card.version, baseRevision: card.revision, keys: pfOperationKeys(card.document), at: Date.now() });
          setEpoch((value) => value + 1);
        }}>Перенести на новую версию</button>}
      </div>}
      {!stale && resumed != null && <div className="pfe-note" role="status">
        <span>Продолжена несохранённая правка от {timeOf(resumed)}</span>
        <button type="button" className="secondary small" onClick={() => {
          const draft = pfEditable(card.document);
          setResumed(null);
          if (!draft) { remember(null); return; }
          remember({ ...now, state: { draft, base: null, renamed: [] }, at: Date.now() });
          setEpoch((value) => value + 1);
        }}>Отбросить</button>
      </div>}
    </>;
    const blocked = stale ? "Карточка изменилась — правка схемы устарела" : null;
    const editor = now.mode === "list"
      ? <EtkPfList key={`list:${epoch}`} card={card} list={list} selected={Math.max(0, current - 1)} onSaved={onRouteSaved} onClose={close}
        onPick={onListPick} title={listTitle} sub={listSub} initial={now.state} onDraft={keep("list")} baseVersion={now.baseVersion} blocked={blocked}
        onScheme={(state) => remember({ ...(live.current ?? now), mode: "scheme", state })} />
      : <PfSchemeEdit key={`scheme:${epoch}`} card={card} list={list} batch={batch} title={title} opNote={opNote} art={art} initial={now.state}
        baseVersion={now.baseVersion} blocked={blocked} zoomKey={`${card.id}:card`} onDraft={keep("scheme")} onSaved={onRouteSaved} onClose={close}
        onList={(state) => remember({ ...(live.current ?? now), mode: "list", state })} />;
    return <>{notices}{editor}</>;
  }
  return <EtkRouteDiagram route={route} list={list} batch={batch} current={current} onPick={onPick} title={title} opNote={opNote} art={art}
    onOpenPf={onOpenPf} taskHref={taskHref} progress={progress} headNote={headNote} zoomKey={card.id} sketches
    actions={canEdit ? <button type="button" className="secondary small" onClick={start}>Править схему</button> : null} />;
}
