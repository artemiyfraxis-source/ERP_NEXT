import { useEffect, useMemo, useRef, useState } from "react";
import { operationsApi } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { countLabel, formatDate } from "./format";
import { NOTIFICATIONS_CHANGED } from "./NotificationBell";
import { notificationKind, type NotificationTone } from "./notificationLabels";
import { notificationsApi, openNotificationPlace, type DeleteSelector, type LinkedNotification } from "./notificationLinks";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import "./notifications.css";

type NotificationItem = LinkedNotification;
const FORMS = ["уведомление", "уведомления", "уведомлений"] as const;

const CHIP_TONE: Record<NotificationTone, Tone> = { ok: "success", warn: "warning", danger: "danger", info: "info", neutral: "neutral" };

function deletedText(count: number) {
  return count > 0 ? `Удалено уведомлений: ${count}` : "Удалять нечего";
}

/** Длинное тело (старая сводка, несоответствие с пояснением) свёрнуто до трёх строк; раскрывается кнопкой — и на
 *  планшете, где подсказки при наведении нет. */
function isLong(body: string) {
  return body.split("\n").length > 3 || body.length > 180;
}

export function NotificationsPage() {
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [unread, setUnread] = useState(0);
  // Прочитанных во всём ящике (сервер), а не среди показанных строк: столько удалит «Удалить прочитанные».
  const [readTotal, setReadTotal] = useState(0);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  // Своё событие NOTIFICATIONS_CHANGED страница не перечитывает; чужое (колокольчик поверх страницы) — перечитывает.
  const announcing = useRef(false);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  // Удаление ждёт «Удалить N» в окне ERP: прочитанные (scope) или выбранные строки (SHELL-11).
  const [asking, setAsking] = useState<{ selector: DeleteSelector; count: number; unread: number } | null>(null);

  async function load() {
    setError("");
    try {
      const result = await notificationsApi.inbox();
      setItems(result.notifications);
      setUnread(result.unread);
      setReadTotal(result.read);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось загрузить уведомления");
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => {
    void load();
    const changed = () => { if (!announcing.current) void load(); };
    window.addEventListener(NOTIFICATIONS_CHANGED, changed);
    return () => window.removeEventListener(NOTIFICATIONS_CHANGED, changed);
  }, []);

  /** Новое число непрочитанных — на странице и в колокольчике на каждом экране. */
  function publishUnread(count: number) {
    setUnread(count);
    announcing.current = true;
    try {
      window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED, { detail: count }));
    } finally {
      announcing.current = false;
    }
  }

  /** Одно действие за раз: ошибка показывается баннером, строки остаются как были. */
  async function run(failure: string, action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : failure);
      throw reason;
    } finally {
      setBusy(false);
    }
  }

  /** Кнопки вне таблицы: ошибка уже в баннере, ждать результат им нечего. */
  const quietly = (action: Promise<void>) => { void action.catch(() => undefined); };

  function markRead(ids: string[] = []) {
    return run("Не удалось отметить уведомление", async () => {
      const result = await operationsApi.markRead(ids);
      publishUnread(result.unread);
      const marked = items.filter((item) => !item.read && (!ids.length || ids.includes(item.id))).length;
      setReadTotal((current) => current + (ids.length ? marked : unread));  // «Прочитать все» — весь ящик
      setItems((current) => current.map((item) => !ids.length || ids.includes(item.id) ? { ...item, read: true } : item));
    });
  }

  /** Строка, отмеченные строки или «Удалить прочитанные». «Удалить все» больше нет (SHELL-11); непрочитанное сервер
   *  удаляет только с подтверждением окна, которое назвало, сколько их. */
  function remove(selector: DeleteSelector, confirmed: boolean) {
    return run("Не удалось удалить уведомления", async () => {
      const result = await notificationsApi.remove(selector, confirmed);
      publishUnread(result.unread);
      const gone = (item: NotificationItem) => "one" in selector ? item.id === selector.one
        : "ids" in selector ? selector.ids.includes(item.id) : item.read;
      setReadTotal((current) => "scope" in selector ? 0 : current - items.filter((item) => gone(item) && item.read).length);
      setItems((current) => current.filter((item) => !gone(item)));
      if (!("one" in selector)) setNotice(deletedText(result.deleted));
    });
  }

  /** Прочитанное по одной строке удаляется сразу; остальное — после окна ERP с числом. */
  function askDelete(rows: NotificationItem[], selector: DeleteSelector) {
    if ("scope" in selector) {
      if (readTotal > 0) setAsking({ selector, count: readTotal, unread: 0 });
      return;
    }
    if (!rows.length) return;
    if ("one" in selector && rows[0].read) { quietly(remove(selector, false)); return; }
    setAsking({ selector, count: rows.length, unread: rows.filter((item) => !item.read).length });
  }

  function toggle(id: string) {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  }

  /** Строка ведёт к делу: открыть его экран, уведомление — прочитано. */
  function follow(item: NotificationItem) {
    if (!item.link) return;
    if (!item.read) quietly(markRead([item.id]));
    openNotificationPlace(item.link);
  }

  const columns = useMemo<DataColumn<NotificationItem>[]>(() => [
    { key: "at", title: "Получено", width: 140, value: (item) => item.created_at, render: (item) => formatDate(item.created_at) },
    {
      key: "kind", title: "Тип", width: 130, value: (item) => notificationKind(item.type).label, filter: true,
      render: (item) => {
        const kind = notificationKind(item.type);
        return <StatusChip tone={CHIP_TONE[kind.tone]}>{kind.label}</StatusChip>;
      },
    },
    {
      key: "title", title: "Событие", wrap: true, grow: true, value: (item) => `${item.title} ${item.body}`,
      render: (item) => {
        const open = expanded.has(item.id);
        return <>
          <strong className="notification-title">{item.title}</strong>
          {item.body && <span className={open ? "notification-body open" : "notification-body"}>{item.body}</span>}
          {item.body && isLong(item.body) && <button type="button" className="link-button notif-more" aria-expanded={open}
            onClick={(event) => { event.stopPropagation(); toggle(item.id); }}>{open ? "▴ Свернуть" : "▾ Весь текст"}</button>}
        </>;
      },
    },
    {
      key: "link", title: "Куда", wrap: true, width: 200, maxWidth: 200, value: (item) => item.link?.label ?? "",
      // Two short lines («Открыть PL614К.1-1» / «в «Приёмке с производства»»): the column stays narrow and the row's
      // actions stay on screen on a 1024 px tablet (review of #1316).
      render: (item) => {
        if (!item.link) return <span className="muted">—</span>;
        const [what, where = ""] = item.link.label.split(/ (?=в «)/);
        return <button type="button" className="link-button notif-place" aria-label={item.link.label}
          onClick={(event) => { event.stopPropagation(); follow(item); }}>
          <span>{what}</span>{where && <span>{where}</span>}
        </button>;
      },
    },
    {
      key: "actions", title: "Действия", width: 110, value: () => "",
      render: (item) => <span className="row-actions" onClick={(event) => event.stopPropagation()}>
        {!item.read && <button type="button" className="link-button" disabled={busy} onClick={() => quietly(markRead([item.id]))}>Прочитано</button>}
        <button type="button" className="link-button danger-link" disabled={busy} onClick={() => askDelete([item], { one: item.id })}>Удалить</button>
      </span>,
    },
  ], [busy, expanded, readTotal]); // eslint-disable-line react-hooks/exhaustive-deps

  return <section className="page notifications-page">
    <header className="page-head"><h1>Уведомления</h1><span className="page-count">{unread > 0 ? `${unread} непрочитанных` : "всё прочитано"}</span>
      {items.length > 0 && <div className="page-actions notifications-actions">
        {readTotal > 0 && <button type="button" className="link-button danger-link" disabled={busy}
          onClick={() => askDelete([], { scope: "read" })}>Удалить прочитанные ({readTotal})</button>}
        {unread > 0 && <button type="button" className="secondary" disabled={busy} onClick={() => quietly(markRead())}>Прочитать все</button>}
      </div>}
    </header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    {loaded && <DataTable
      label="Уведомления" rows={items} columns={columns} rowKey={(item) => item.id} storageKey="notifications"
      emptyText="Новых событий пока нет."
      rowClassName={(item) => [item.read ? "notif-read" : "notif-unread", item.link ? "notif-linked" : ""].join(" ")}
      rowTitle={(item) => item.link?.label ?? ""}
      onRowClick={follow}
      presets={[{ label: "Непрочитанные", test: (item) => !item.read }]}
      bulkActions={[
        { label: "Прочитано", disabled: (rows) => rows.every((item) => item.read), run: (rows) => markRead(rows.map((item) => item.id)) },
        { label: "Удалить отмеченные", run: async (rows) => askDelete(rows, { ids: rows.map((item) => item.id) }) },
      ]}
    />}
    {!loaded && !error && <div className="empty">Загрузка…</div>}
    {asking && <PageWindow label="Удалить уведомления" size="confirm" close={() => { if (!busy) setAsking(null); }}>
      <div className="panel notifications-confirm">
        <h2>Удалить {countLabel(asking.count, FORMS)}?</h2>
        <p>{asking.unread > 0
          ? `Среди них непрочитанных: ${asking.unread}. Удалённое не вернуть.`
          : "Удалённое не вернуть."}</p>
        <div className="form-actions">
          <button type="button" className="secondary" disabled={busy} onClick={() => setAsking(null)}>Отмена</button>
          <button type="button" className="primary danger" disabled={busy}
            onClick={() => { const { selector } = asking; setAsking(null); quietly(remove(selector, true)); }}>
            Удалить {countLabel(asking.count, FORMS)}
          </button>
        </div>
      </div>
    </PageWindow>}
  </section>;
}
