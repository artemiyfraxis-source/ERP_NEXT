import { useRef, useState } from "react";
import type { Principal, ProjectTechcard } from "./api";
import { EtkWindowHead } from "./EtkSheetShell";
import { PageWindow } from "./PageWindow";
import { EtkSheet, GeneratorPane, useCardSetupUnits } from "./ProjectEtk";
import { formatServerMoment } from "./serverTime";
import { StatusChip } from "./StatusChip";
import type { TechcardRow } from "./techcardsListApi";
import { backToProject, useWindowGuard, type Opened } from "./TechcardsPage";
import { usePendingGeneratorDraft } from "./useGeneratorDraft";
import { WindowHead } from "./WindowHead";

/** ЭТК изделия окном поверх списка (владелец: записи открываются окнами; аудит 09.12 «одно окно ЭТК по клику на
    строку»): список остаётся на месте и с той же прокруткой, у окна своя прокрутка, адрес помнит `?card=`. */
export function TechcardWindow({ row, opened, principal, canGenerate, onChange, close }: {
  row: TechcardRow | undefined; opened: Opened; principal: Principal; canGenerate: boolean;
  onChange: (card: ProjectTechcard) => void; close: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  // Лист ЭТК сообщает о несохранённом сам (onDirtyChange); правка операции открыта на его месте — шапка окна и
  // генератор скрыты, × и Esc у правки свои (назад к листу).
  const etkDirty = useRef(false);
  const genDirty = useRef(false);
  const [editing, setEditing] = useState(false);
  const { guard, dialog: ask, fieldProps, saved } = useWindowGuard(box, () => etkDirty.current || genDirty.current);
  const guardedClose = () => guard(close);
  // Сохранение в окне вернуло карточку — набранное записано, флаг ввода сбрасывается.
  const changed = (updated: ProjectTechcard) => { saved(); onChange(updated); };
  const card = opened.card;
  const issued = card?.status === "Выдана";
  // Тело окна — лист ЭТК или генератор (RD9: генератор живёт в теле окна, не под листом). Не собранная ЭТК открывается
  // генератором, собранная (черновик или выданная) — листом. Генератор, раз открытый, остаётся в памяти.
  const [view, setView] = useState<"sheet" | "generator">("sheet");
  const [genOpened, setGenOpened] = useState(false);
  const [seenId, setSeenId] = useState("");
  if (card && card.id !== seenId) {
    setSeenId(card.id);
    // Нечего показать листом (ЭТК ещё не собрана) — сразу генератор; собранный черновик и выданная — листом.
    const toGenerator = canGenerate && card.status !== "Выдана" && !card.document;
    setView(toGenerator ? "generator" : "sheet");
    setGenOpened(toGenerator);
  }
  const openGenerator = () => { setView("generator"); setGenOpened(true); box.current?.closest(".page-window")?.scrollTo?.({ top: 0 }); };
  const pending = usePendingGeneratorDraft({ user: canGenerate ? principal.user.id : undefined, project: card?.project ?? "", index: card?.item_index ?? "", document: card?.document });
  const [notice, setNotice] = useState("");
  const setupUnits = useCardSetupUnits(card?.id ?? "");
  const head = card ?? row;
  const label = head ? `ЭТК ${head.project} · ${head.item_index}` : "ЭТК";
  const genTab = issued ? "Пересборка" : "Генератор";
  // Окно ЭТК и генератор — окно-таблица (провода, разъёмы, операции): по ширине таблицы, до 96 % экрана (PRINCIPLES «Ширина»).
  return <PageWindow label={label} size="table" close={guardedClose}>
    <div ref={box} className="panel tc-window" {...fieldProps}>
      {!editing && (card
        ? <EtkWindowHead card={card} close={guardedClose}>
          <button type="button" className="secondary small" title="Открыть карточку проекта" onClick={() => guard(() => backToProject(card.project))}>Карточка проекта {card.project}</button>
        </EtkWindowHead>
        : <WindowHead close={guardedClose} title={head ? `${head.project} · ${head.item_index}` : "Техкарта"} sub={head?.product_name}>
          {head && <StatusChip status={head.status} />}
          {head && <button type="button" className="secondary small" title="Открыть карточку проекта" onClick={() => guard(() => backToProject(head.project))}>Карточка проекта {head.project}</button>}
        </WindowHead>)}
      {opened.error && <div className="error-banner" role="alert">{opened.error}</div>}
      {!card && !opened.error && <p className="empty">Загрузка…</p>}
      {notice && !editing && <div className="success-banner" role="status">{notice}</div>}
      {/* Лист выданной ЭТК — без второй полосы вкладок: «Пересобрать» стоит в нижней полосе листа; полоса остаётся у черновика и в генераторе (назад к листу). */}
      {card && canGenerate && !editing && (view === "generator" || !issued || pending) && <div className="tc-window-views">
        {(view === "generator" || !issued) && <div className="seg-tabs sub" role="tablist" aria-label="ЭТК или генератор">
          <button type="button" role="tab" aria-selected={view === "sheet"} className={view === "sheet" ? "on" : ""} onClick={() => setView("sheet")}>
            {issued ? `Лист ЭТК · ревизия ${card.revision}` : "Лист ЭТК"}</button>
          <button type="button" role="tab" aria-selected={view === "generator"} className={view === "generator" ? "on" : ""} onClick={openGenerator}>{genTab}</button>
        </div>}
        {issued && pending && view === "sheet" && <span className="tc-window-pending" role="status">
          Черновик пересборки от {formatServerMoment(pending)}, не выпущен · <button type="button" className="link-button" onClick={openGenerator}>Открыть</button></span>}
      </div>}
      {card && <article className="project-etk tc-etk">
        <div className="etk-part" hidden={view !== "sheet" && canGenerate}>
          <EtkSheet card={card} principal={principal} compactHead title={<strong>ЭТК</strong>} setupUnits={setupUnits} onChange={changed} onRebuild={issued && canGenerate ? openGenerator : undefined}
            onDirtyChange={(dirty) => { etkDirty.current = dirty; }}
            onEditingChange={(value) => { setEditing(value); if (value) box.current?.closest(".page-window")?.scrollTo?.({ top: 0 }); }} />
        </div>
        {canGenerate && genOpened && <div className="etk-part" hidden={editing || view !== "generator"}>
          <GeneratorPane key={card.id} card={card} principal={principal} onChange={changed} onDirtyChange={(dirty) => { genDirty.current = dirty; }} onDone={(updated, message) => {
            // Выпущенная ЭТК открывается листом; итог — строкой наверху окна. Черновик остаётся в генераторе.
            if (updated.status === "Выдана") setView("sheet");
            setNotice(message);
            box.current?.closest(".page-window")?.scrollTo({ top: 0 });
          }} />
        </div>}
      </article>}
    </div>
    {ask}
  </PageWindow>;
}
