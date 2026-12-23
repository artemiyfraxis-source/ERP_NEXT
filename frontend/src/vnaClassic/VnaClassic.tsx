import { useLayoutEffect, useRef, useState, type ComponentProps } from "react";
import { useConfirm } from "../useConfirm";
import { Typed } from "./typed";
import { VnaBench } from "./VnaBench";
import "./VnaClassic.css";
import standCss from "./VnaStand.css?url";
import wizardCss from "./VnaWizard.css?url";

const CSS_WAIT_MS = 5000;

/** Старое окно стенда ВАЦ. Его таблицы подключены, только пока оно открыто, и стоят раньше общих: при равном весе правил побеждает
 *  styles.css — как и на `main`, где стили экранов собраны до него. Метка `.vna-classic` стоит на `body`: окна ERP рисуются порталом, рядом
 *  с приложением, а не внутри этого блока. */
export default function VnaClassic({ onNew, ...bench }: ComponentProps<typeof VnaBench> & { onNew: () => void }) {
  const [styled, setStyled] = useState(false);
  const [ask, askWindow] = useConfirm();
  const typed = useRef(new Set<object>());
  const toNew = async () => {
    if (typed.current.size && !await ask({ title: "Перейти в новое окно?", action: "Перейти в новое окно", text: "Набранное в этом окне не сохранится: своя сборка, причина, выбранная мера." })) return;
    onNew();
  };
  useLayoutEffect(() => {
    let waiting = 2;
    const arrived = () => { waiting -= 1; if (waiting === 0) setStyled(true); };
    const first = document.head.querySelector('link[rel="stylesheet"], style');
    const links = [wizardCss, standCss].map((href) => {
      const link = document.createElement("link");
      link.rel = "stylesheet"; link.href = href; link.dataset.vnaClassic = "";
      link.addEventListener("load", arrived); link.addEventListener("error", arrived);
      document.head.insertBefore(link, first);
      return link;
    });
    // Таблицы не дошли — окно без вида лучше, чем никакого.
    const late = window.setTimeout(() => setStyled(true), CSS_WAIT_MS);
    document.body.classList.add("vna-classic");
    return () => { window.clearTimeout(late); links.forEach((link) => link.remove()); document.body.classList.remove("vna-classic"); };
  }, []);
  return <>
    <p className="vna-classic-line" role="note">Старое окно стенда — временно, до проверки нового на приборе · <button type="button" className="link-button" onClick={() => void toNew()}>Новое окно</button></p>
    {askWindow}
    {styled ? <Typed.Provider value={typed.current}><VnaBench {...bench} /></Typed.Provider> : <p className="empty" role="status">Загрузка…</p>}
  </>;
}
