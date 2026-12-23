import { Component, type ErrorInfo, type ReactNode } from "react";
import type { VnaWindow } from "./vnaWindowChoice";

const NAME: Record<VnaWindow, string> = { new: "Новое окно", classic: "Старое окно" };

/** Окно стенда упало или не загрузилось — второе должно открываться всегда: его кнопка здесь, а не в меню упавшего. Временно, вместе с
 *  папкой `vnaClassic`. */
export class VnaWindowGuard extends Component<{ shown: VnaWindow; other: () => void; failed: () => void; close: () => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() { return { failed: true }; }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    console.error(`ERP: ${NAME[this.props.shown].toLowerCase()} стенда ВАЦ не открылось`, error, info.componentStack);
    this.props.failed();
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const { shown, other, close } = this.props;
    return <section className="vna-window-guard" aria-label="Окно стенда не открылось">
      <p className="error-banner" role="alert">{NAME[shown]} стенда не открылось из-за ошибки. Сеанс на сервере не закрыт — продолжайте во втором окне и сообщите в техотдел.</p>
      {shown === "new" && <p className="machine-muted">Стенд сеанса собран в новом окне — заменить переход у КБ старое не сможет: сервер откажет.</p>}
      <div className="form-actions">
        <button type="button" className="secondary" onClick={close}>Закрыть</button>
        <button type="button" className="secondary" onClick={() => window.location.reload()}>Обновить страницу</button>
        <button type="button" className="primary" onClick={other}>{NAME[shown === "new" ? "classic" : "new"]}</button>
      </div>
    </section>;
  }
}
