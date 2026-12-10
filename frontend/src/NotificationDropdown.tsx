import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { operationsApi } from "./api";
import { formatMoment } from "./format";
import { openNotificationPlace, type LinkedNotification } from "./notificationLinks";
import "./notifications.css";

const SHOWN = 6;
const WIDTH = 420;

/** Колокольчик открывается поверх экрана (PRINCIPLES.md §5, макет 05-bell-dropdown): последние уведомления, у каждого —
 *  ссылка к делу; щелчок открывает экран и отмечает прочитанным. «Все уведомления» — страница со всеми. */
export function NotificationDropdown({ anchor, close, openAll, onUnread }: {
  anchor: HTMLElement | null; close: () => void; openAll: () => void; onUnread: (count: number) => void;
}) {
  const [items, setItems] = useState<LinkedNotification[] | null>(null);
  const [unread, setUnread] = useState(0);
  const [error, setError] = useState("");
  const [spot, setSpot] = useState<{ top: number; left: number }>({ top: 56, left: 16 });
  const panel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    operationsApi.notifications()
      .then((result) => { if (alive) { setItems(result.notifications.slice(0, SHOWN)); setUnread(result.unread); } })
      .catch((reason) => { if (alive) { setItems([]); setError(reason instanceof Error ? reason.message : "Не удалось загрузить уведомления"); } });
    return () => { alive = false; };
  }, []);

  // Под колокольчиком, не выходя за край окна.
  useLayoutEffect(() => {
    const rect = anchor?.getBoundingClientRect();
    if (!rect) return;
    setSpot({ top: rect.bottom + 6, left: Math.max(8, Math.min(rect.left, window.innerWidth - WIDTH - 8)) });
  }, [anchor]);

  useEffect(() => {
    panel.current?.focus();
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") { event.preventDefault(); close(); } };
    const onDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (!panel.current?.contains(target) && !anchor?.contains(target)) close();
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => { document.removeEventListener("keydown", onKey); document.removeEventListener("mousedown", onDown); };
  }, [anchor, close]);

  function publish(count: number) {
    setUnread(count);
    onUnread(count);
  }

  function readAll() {
    operationsApi.markRead([])
      .then((result) => { publish(result.unread); setItems((current) => current?.map((item) => ({ ...item, read: true })) ?? null); })
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Не удалось отметить"));
  }

  function follow(item: LinkedNotification) {
    if (!item.read) operationsApi.markRead([item.id]).then((result) => publish(result.unread)).catch(() => undefined);
    close();
    if (item.link) openNotificationPlace(item.link); else openAll();
  }

  return createPortal(
    <div ref={panel} className="notif-dropdown" role="dialog" aria-label="Уведомления" tabIndex={-1}
      style={{ top: spot.top, left: spot.left, width: `min(${WIDTH}px, calc(100vw - 16px))` }}>
      <div className="notif-dropdown-head">
        <strong>Уведомления</strong>
        {unread > 0 && <span className="notif-dropdown-count">{unread} новых</span>}
        {unread > 0 && <button type="button" className="link-button" onClick={readAll}>Прочитать все</button>}
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {items === null && <div className="empty">Загрузка…</div>}
      {items !== null && !items.length && !error && <div className="empty">Новых событий нет.</div>}
      {items !== null && items.length > 0 && <ul className="notif-dropdown-list">
        {items.map((item) => <li key={item.id}>
          <button type="button" className={item.read ? "notif-dropdown-item" : "notif-dropdown-item unread"} onClick={() => follow(item)}>
            <span className="notif-dropdown-title">{item.title}</span>
            <span className="notif-dropdown-time">{formatMoment(item.created_at)}</span>
            {item.body && <span className="notif-dropdown-body">{item.body}</span>}
            {item.link && <span className="notif-dropdown-link">{item.link.label} →</span>}
          </button>
        </li>)}
      </ul>}
      <div className="notif-dropdown-foot">
        <span className="muted">Esc — закрыть</span>
        <button type="button" className="link-button" onClick={() => { close(); openAll(); }}>Все уведомления →</button>
      </div>
    </div>,
    document.body,
  );
}
