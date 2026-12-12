import { useState } from "react";
import type { EtkRoute, ProjectTechcard } from "./api";
import { EtkPfList, type EtkPfListOperation } from "./EtkPfList";
import type { PfArt } from "./etkPfArt";
import type { EtkPfGroup } from "./etkRoute";
import { EtkRouteDiagram } from "./EtkRouteDiagram";
import type { PfBlockProgress } from "./PfScheme";

/* Вкладка «Схема ПФ» листа ТК: схема для чтения (PfScheme через EtkRouteDiagram) или правка ПФ («Править ПФ»), пока
   её не сохранят или не отменят. Выбор «схема или правка» живёт здесь, не в ProjectEtk: правку на схеме (TC-E T4) меняют
   только этот файл, ход производства (T3a) приходит готовым через `progress`. */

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
  /** Право править схему: кнопка «Править ПФ». */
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
  const [editing, setEditing] = useState(false);
  if (editing) return <EtkPfList card={card} list={list} selected={Math.max(0, current - 1)} onSaved={onRouteSaved} onClose={() => setEditing(false)}
    onPick={onListPick} title={listTitle} sub={listSub} />;
  return <EtkRouteDiagram route={route} list={list} batch={batch} current={current} onPick={onPick} title={title} opNote={opNote} art={art}
    onOpenPf={onOpenPf} taskHref={taskHref} progress={progress} zoomKey={card.id}
    actions={canEdit ? <button type="button" className="secondary small" onClick={() => { onEditStart?.(); setEditing(true); }}>Править ПФ</button> : null} />;
}
