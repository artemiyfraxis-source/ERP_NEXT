import { useLayoutEffect, type ComponentProps } from "react";
import { VnaBench } from "./VnaBench";
import "./VnaClassic.css";

/** Старое окно стенда ВАЦ. Его стили живут только под `.vna-classic`: метка стоит на `body`, потому что окна ERP рисуются порталом рядом с
 *  приложением, а не внутри этого блока. Окно закрыли или сменили — метки нет, и старые правила ни на что не действуют. */
export default function VnaClassic({ onNew, ...bench }: ComponentProps<typeof VnaBench> & { onNew: () => void }) {
  useLayoutEffect(() => {
    document.body.classList.add("vna-classic");
    return () => document.body.classList.remove("vna-classic");
  }, []);
  return <>
    <p className="vna-classic-line" role="note">Старое окно стенда — временно, до проверки нового на приборе · <button type="button" className="link-button" onClick={onNew}>Новое окно</button></p>
    <VnaBench {...bench} />
  </>;
}
