import type { ReactNode } from "react";
import { PageWindow } from "./PageWindow";
import { noticeEmpty, type PageNotice } from "./taskCardApi";
import "./taskCard.css";

/** Подтверждение с последствиями в окне ERP (как «Снять» на доске): что заденет действие, отмена и действие. */
export function ConfirmWindow({ title, subject, lines, warn = false, confirmLabel, cancelLabel = "Отмена", danger = false, busy = false, onConfirm, close, children }: {
  title: string;
  subject?: ReactNode;
  lines: ReactNode[];
  /** Строки — предупреждения (оранжевые), а не перечень последствий. */
  warn?: boolean;
  confirmLabel: string;
  cancelLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  close: () => void;
  children?: ReactNode;
}) {
  return <PageWindow label={title} size="confirm" dismissable close={close}>
    <div className="panel tc-confirm">
      <div className="manual-stock-head"><h2>{title}</h2></div>
      {subject && <p>{subject}</p>}
      <ul className={`tc-lines${warn ? " warn" : ""}`}>{lines.map((line, index) => <li key={index}>{line}</li>)}</ul>
      {children}
      <div className="form-actions">
        <button type="button" className="secondary" onClick={close}>{cancelLabel}</button>
        <button type="button" className={danger ? "primary danger" : "primary"} disabled={busy} onClick={onConfirm}>{confirmLabel}</button>
      </div>
    </div>
  </PageWindow>;
}

/** Ответ сервера над страницей: записано — зелёным, предупреждения — оранжевым по строке, «Сдвинуто» — отдельным списком. */
export function PageNoticeView({ notice, close }: { notice: PageNotice; close: () => void }) {
  if (noticeEmpty(notice)) return null;
  return <div className="tc-notice" role="status">
    {notice.done.length > 0 && <div className="success-banner">{notice.done.map((line) => <div key={line}>{line}</div>)}</div>}
    {notice.warnings.length > 0 && <div className="warning-inline"><ul className="tc-lines warn">{notice.warnings.map((line) => <li key={line}>{line}</li>)}</ul></div>}
    {notice.moved.length > 0 && <div className="tc-moved"><b>Сдвинуто</b><ul className="tc-lines">{notice.moved.map((line) => <li key={line}>{line}</li>)}</ul></div>}
    <button type="button" className="link-button" onClick={close}>Скрыть</button>
  </div>;
}
