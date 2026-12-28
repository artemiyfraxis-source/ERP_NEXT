import { useCallback, useEffect, useMemo, useState } from "react";
import { kitsetsApi, techcardsApi, type KitsetCard, type Principal, type ProjectTechcard } from "./api";
import { exclusionText } from "./ProjectSostavTab";
import { GEN_BUTTONS_MAX, KbPicker } from "./ProjectCardView";
import { GeneratorPane, pendingTechcard, useTechcard } from "./ProjectEtk";

/** «Генератор» карточки проекта (SUPPLYMAP renderGen_ / mountGen_): сверху сборки проекта, ниже генератор выбранной.
    Открытие генератора ничего не пишет (PRJ-04): карточку ТК сборки заводит первое настоящее действие — ввод в форме
    (схема ПФ), «Сохранить черновик», «Выпустить» (`ensureCard` в панели генератора). */
export function GenTab({ card, principal, index, pick, done, builtId, onBuiltChange, openDrawing }: {
  card: KitsetCard; openDrawing: (index: string) => void; principal: Principal; index: string; pick: (index: string) => void; done: (index: string) => void;
  builtId: string; onBuiltChange: (draftId: string) => void;
}) {
  const assembly = card.assemblies.find((item) => item.index === index);
  const known = assembly?.techcard?.card_id || "";
  // Заведённая из панели карточка: держится, пока открыта эта сборка, и не даёт панели пересоздаться, когда карточка проекта перечитается.
  const [made, setMade] = useState<ProjectTechcard | null>(null);
  const madeFor = made && made.project === card.project && made.item_index === index ? made : null;
  const { card: loaded, setCard: setLoaded, error: loadError } = useTechcard(madeFor ? "" : known);
  const blank = useMemo(() => (assembly && !known && !assembly.excluded
    ? pendingTechcard(card.project, assembly.index, assembly.name, card.calc_source) : null), [card.project, assembly?.index, assembly?.name, known, assembly?.excluded, card.calc_source]);  // eslint-disable-line react-hooks/exhaustive-deps
  const techcard = madeFor ?? (known ? loaded : blank);
  const onChange = useCallback((next: ProjectTechcard) => { setMade(next); setLoaded(next); }, [setLoaded]);
  const ensureCard = useCallback(async () => {
    const { card_id } = await kitsetsApi.openTechcard(card.project, index);
    return techcardsApi.get(card_id);
  }, [card.project, index]);
  // Одна-две сборки — генератор первой открывается сразу, без лишнего клика (аудит 10.10, ПР-10). Снятые с заказа не в счёт.
  const live = card.assemblies.filter((item) => !item.excluded);
  const first = !index && live.length > 0 && live.length <= 2 ? live[0].index : "";
  useEffect(() => { if (first) pick(first); }, [first]);  // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="kit-pane">
    {card.assemblies.length > GEN_BUTTONS_MAX
      // Много КБ: выбор списком (как на вкладке «ТК»); тот же `pick`, что у кнопок, — форма генератора ведёт себя так же.
      ? <KbPicker assemblies={card.assemblies} value={index} pick={pick} what="Генератор" />
      : <div className="seg-tabs sub" role="tablist" aria-label="Сборка">{card.assemblies.map((item) =>
      // Снятая с заказа КБ — зачёркнута и не выбирается: генератор завёл бы ей техкарту.
      item.excluded
        ? <button key={item.index} role="tab" aria-selected={false} className="kb-off-tab" disabled title={`${item.index} снята с заказа: ${exclusionText(item.excluded)}`}>{item.index}</button>
        : <button key={item.index} role="tab" aria-selected={item.index === index} className={item.index === index ? "on" : ""} onClick={() => pick(item.index)}>{item.index}</button>)}</div>}
    {!index && !first && <div className="empty">{card.assemblies.length ? "Выберите сборку — генератор откроется здесь." : "В проекте нет сборок."}</div>}
    {index && !assembly && <div className="empty">{index} в проекте нет — выберите сборку из списка.</div>}
    {assembly && <p className="kit-meta"><strong>{assembly.index}</strong> {assembly.name} · кол-во {assembly.run} · ТК: {assembly.techcard?.issued ? `готова, ревизия ${assembly.techcard.revision}` : assembly.techcard?.stages ? "черновик" : assembly.techcard ? "не собрана" : "нет"}{assembly.kd.some((document) => document.kind === "harness") && <> · <button className="link-button" onClick={() => openDrawing(assembly.index)}>Чертёж жгута</button></>}</p>}
    {loadError && <div className="error-banner" role="alert">{loadError}</div>}
    {assembly && !loadError && !techcard && !assembly.excluded && <div className="empty">Читаю состав {index}…</div>}
    {assembly?.excluded && <div className="empty">{assembly.index} снята с заказа — генератор для неё не открывается.</div>}
    {techcard && !assembly?.excluded && <GeneratorPane key={`${card.project}:${index}`} card={techcard} principal={principal} onChange={onChange} ensureCard={ensureCard} builtId={builtId} onBuiltChange={onBuiltChange} onOpenDrawing={() => openDrawing(index)}
      onDone={(updated) => { if (updated.status === "Выдана") done(index); }} />}
  </div>;
}
