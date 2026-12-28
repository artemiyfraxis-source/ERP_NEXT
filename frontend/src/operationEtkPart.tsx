import type { ComponentProps } from "react";
import { LazyPart, lazyPart } from "./lazySection";

const Body = lazyPart(() => import("./OperationEtk"), (module) => module.OperationEtk, "OperationEtk");

/** «ЭТК операции» — и в «Заданиях», и на «Сегодня»: тело окна качается по щелчку «ЭТК». Пока качается — та же шапка с
 *  «×»; всё окно, с кнопками работы, появляется разом, поэтому набрать в нём что-то раньше нечего. */
export const OperationEtk = Object.assign(function OperationEtk(props: ComponentProps<typeof Body>) {
  return <LazyPart key={props.operation.id} frame={(content) => <div className="panel mo-etk">
    <div className="manual-stock-head"><div><h2>{props.title}</h2></div>
      <button type="button" className="win-x" aria-label="Закрыть" onClick={props.close}>×</button></div>
    {content}</div>}>
    <Body {...props} />
  </LazyPart>;
}, { preload: Body.preload, ahead: Body.ahead });
