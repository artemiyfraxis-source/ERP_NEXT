import { useRef, useState } from "react";
import type { KitsetAssembly, Principal, ProjectTechcard } from "./api";
import { PendingLesson } from "./AssemblyDrafts";
import { EtkWindowHead } from "./EtkSheetShell";
import { PageWindow } from "./PageWindow";
import { EtkSheet, useCardSetupUnits, useTechcard } from "./ProjectEtk";

/** «ТК КБn»: электронная ТК сборки (SUPPLYMAP renderTc_). «Пересобрать» ведёт в генератор этой сборки. */
export function TcTab({ assembly, principal, rebuild, changed, builtId }: { assembly: KitsetAssembly; principal: Principal; rebuild: () => void; changed: () => void; builtId?: string }) {
  const { card, setCard, error } = useTechcard(assembly.techcard?.card_id || "");
  const setupUnits = useCardSetupUnits(assembly.techcard?.card_id || "");
  // «Открыть лист ТК»: тот же лист окном на всю ширину (карточки открываются окнами); вкладка остаётся рабочей.
  const [windowed, setWindowed] = useState(false);
  const [editing, setEditing] = useState(false);
  const [askClose, setAskClose] = useState(false);
  const dirty = useRef(false);
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!card) return <div className="empty">Загрузка техкарты…</div>;
  const onChange = (updated: ProjectTechcard) => { setCard(updated); changed(); };
  const close = () => { if (dirty.current) setAskClose(true); else setWindowed(false); };
  return <>
    {builtId && <PendingLesson draftId={builtId} />}
    <div hidden={windowed}><EtkSheet card={card} principal={principal} onRebuild={rebuild} setupUnits={setupUnits}
      headActions={card.document ? <button type="button" className="secondary small" aria-haspopup="dialog" onClick={() => setWindowed(true)}>Открыть лист ТК</button> : null}
      title={<><strong>{assembly.index}</strong> <span>{assembly.name}</span> <span className="muted">кол-во {assembly.run}</span></>}
      onChange={onChange} /></div>
    {windowed && <PageWindow label={`Лист ТК ${card.project} · ${card.item_index}`} size="table" close={close}>
      <div className="panel tc-window">
        {!editing && <EtkWindowHead card={card} close={close} />}
        <article className="project-etk tc-etk">
          <EtkSheet card={card} principal={principal} compactHead onRebuild={() => { dirty.current = false; setWindowed(false); rebuild(); }} setupUnits={setupUnits} onChange={onChange}
            onDirtyChange={(value) => { dirty.current = value; }} onEditingChange={setEditing} />
        </article>
      </div>
      {askClose && <PageWindow label="Несохранённые правки" size="confirm" close={() => setAskClose(false)}><div className="panel">
        <h2>Закрыть без сохранения?</h2>
        <p>В окне есть несохранённый ввод: если закрыть окно сейчас, он пропадёт.</p>
        <div className="form-actions">
          <button type="button" className="secondary danger-text" onClick={() => { dirty.current = false; setAskClose(false); setWindowed(false); }}>Закрыть без сохранения</button>
          <button type="button" className="primary" onClick={() => setAskClose(false)}>Вернуться к правке</button>
        </div>
      </div></PageWindow>}
    </PageWindow>}
  </>;
}
