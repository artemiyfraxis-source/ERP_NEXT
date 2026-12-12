import { useState } from "react";
import type { EtkRoute, ProjectTechcard } from "./api";
import { EtkPfList, pfEditable, type EtkPfListOperation, type PfEditState } from "./EtkPfList";
import type { PfArt } from "./etkPfArt";
import type { EtkPfGroup } from "./etkRoute";
import { EtkRouteDiagram } from "./EtkRouteDiagram";
import type { PfBlockProgress } from "./PfScheme";
import { PfSchemeEdit } from "./PfSchemeEdit";

/* Вкладка «Схема ПФ» листа ТК: схема для чтения (PfScheme через EtkRouteDiagram) или её правка по «Править схему» —
   на самой схеме (PfSchemeEdit, TC-E T4) или списком (EtkPfList, «Списком» — планшет), пока её не сохранят или не
   отменят. Правка переходит между схемой и списком без потерь. Несохранённая правка помнится, пока открыта вкладка
   браузера (лист ТК закрыли и открыли снова — правка на месте); на сервер уходит только «Сохранить». Ход производства
   (T3a) приходит готовым через `progress`. */

type Session = { mode: "scheme" | "list"; state: PfEditState };
/** Несохранённые правки по карточке и её версии. */
const sessions = new Map<string, Session>();

/** Для тестов: забыть несохранённые правки. */
export function clearPfEditSessions() { sessions.clear(); }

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
  /** Операция из списка правки (0-based индекс). */
  onListPick: (index: number) => void;
  /** Название и вторая строка операции в списке правки. */
  listTitle: (operation: T) => string;
  listSub: (operation: T) => string;
  /** Ход производства по ключу блока (T3a). */
  progress?: Readonly<Record<string, PfBlockProgress>>;
}

export function EtkPfSchemeHost<T extends EtkPfListOperation>({ card, route, list, batch, current, onPick, title, opNote, art, onOpenPf, taskHref,
  canEdit, onEditStart, onRouteSaved, onListPick, listTitle, listSub, progress }: EtkPfSchemeHostProps<T>) {
  const id = `${card.id}:${card.version}`;
  const [resumed] = useState(() => canEdit && sessions.has(id));
  const [session, setSession] = useState<Session | null>(() => (canEdit ? sessions.get(id) ?? null : null));
  const remember = (next: Session | null) => {
    if (next) sessions.set(id, next); else sessions.delete(id);
    setSession(next);
  };
  // Каждая правка — в память (без перерисовки хоста: редактор держит своё состояние).
  const keep = (mode: Session["mode"]) => (state: PfEditState) => { sessions.set(id, { mode, state }); };
  const close = () => remember(null);

  function start() {
    const draft = pfEditable(card.document);
    if (!draft) return;
    onEditStart?.();
    remember({ mode: "scheme", state: { draft, base: null, renamed: [] } });
  }

  if (session?.mode === "list") {
    return <EtkPfList card={card} list={list} selected={Math.max(0, current - 1)} onSaved={onRouteSaved} onClose={close}
      onPick={onListPick} title={listTitle} sub={listSub} initial={session.state} onDraft={keep("list")}
      onScheme={(state) => remember({ mode: "scheme", state })} />;
  }
  if (session?.mode === "scheme") {
    return <PfSchemeEdit card={card} list={list} batch={batch} title={title} opNote={opNote} art={art} initial={session.state} resumed={resumed}
      zoomKey={`${card.id}:card`} onDraft={keep("scheme")} onSaved={onRouteSaved} onClose={close}
      onList={(state) => remember({ mode: "list", state })} />;
  }
  return <EtkRouteDiagram route={route} list={list} batch={batch} current={current} onPick={onPick} title={title} opNote={opNote} art={art}
    onOpenPf={onOpenPf} taskHref={taskHref} progress={progress} zoomKey={card.id}
    actions={canEdit ? <button type="button" className="secondary small" onClick={start}>Править схему</button> : null} />;
}
