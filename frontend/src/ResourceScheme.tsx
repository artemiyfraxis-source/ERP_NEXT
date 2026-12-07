/** Схема ПФ выбранной КБ под Гантом: блоки со стрелками входов, кто/когда назначен, пунктир автоплана. ЗАГЛУШКА — реализует T4. */
import type { DragEvent } from "react";
import type { GhostSlot, KbRef, PfCandidate, PfKey, PfNode } from "./resourceBoardTypes";

export interface ResourceSchemeProps {
  kb: KbRef | null;
  nodes: PfNode[];
  ghosts: GhostSlot[];
  selected: PfKey | null;
  onSelect: (key: PfKey | null) => void;
  /** Начало перетаскивания свободного блока на строку человека (DRAG_PF). */
  onDragStart: (key: PfKey, event: DragEvent) => void;
  /** «Кому быстрее всего» для выбранного блока. */
  candidates: PfCandidate[];
  onPickCandidate: (key: PfKey, candidate: PfCandidate) => void;
  /** Подсветить полосу этого ПФ на Ганте. */
  onShowOnGantt: (key: PfKey) => void;
  onAutoplan: () => void;
  autoplanBusy: boolean;
  canEdit: boolean;
}

export function ResourceScheme(_props: ResourceSchemeProps) {
  return null;
}
