import { useEffect, useMemo, useState } from "react";
import { operationsApi } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { countLabel, formatDate } from "./format";
import { NOTIFICATIONS_CHANGED } from "./NotificationBell";
import { notificationKind, type NotificationTone } from "./notificationLabels";
import { openNotificationPlace, type LinkedNotification } from "./notificationLinks";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import "./notifications.css";

type NotificationItem = LinkedNotification;
/** Что удалить: строку (её «Удалить»), отмеченные строки или все прочитанные. */
type Selector = { one: string } | { ids: string[] } | { scope: "read" };
const FORMS = ["уведомление", "уведомления", "уведомлений"] as const;

const CHIP_TONE: Record<NotificationTone, Tone> = { ok: "success", warn: "warning", danger: "danger", info: "info", neutral: "neutral" };

function deletedText(count: number) {
  return count > 0 ? `Удалено уведомлений: ${count}` : "Удалять нечего";
}

export function NotificationsPage() {
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [unread, setUnread] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  // Удаление ждёт «Удалить N» в окне ERP: прочитанные (scope) или выбранные строки (SHELL-11).
  const [asking, setAsking] = useState<{ selector: Selector; count: number; unread: number } | null>(null);

  async function load() {
    setError("");
    try {
      const result = await operationsApi.notifications();
      setItems(result.notifications);
      setUnread(result.unread);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось загрузить уведомления");
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => { void load(); }, []);

  /** Новое число непрочитанных — на странице и в колокольчике на каждом экране. */
  function publishUnread(count: number) {
    setUnread(count);
    window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED, { detail: count }));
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
      setItems((current) => current.map((item) => !ids.length || ids.includes(item.id) ? { ...item, read: true } : item));
    });
  }

  function deleteOne(id: string) {
    return run("Не удалось удалить уведомление", async () => {
      const result = await operationsApi.deleteNotification(id);
      publishUnread(result.unread);
      setItems((current) => current.filter((item) => item.id !== id));
    });
  }

  /** Выбранные строки (ids) или «Удалить прочитанные» (scope). «Удалить все» больше нет (SHELL-11): непрочитанное
   *  удаляется только отмеченным, и окно называет, сколько среди них непрочитанных. */
  function deleteMany(selector: { scope: "read" } | { ids: string[] }) {
    return run("Не удалось удалить уведомления", async () => {
      const result = await operationsApi.deleteNotifications(selector);
      publishUnread(result.unread);
      setItems((current) => current.filter((item) =>
        "ids" in selector ? !selector.ids.includes(item.id) : !item.read));
      setNotice(deletedText(result.deleted));
    });
  }

  function confirmDelete(rows: NotificationItem[], selector: Selector) {
    if (!rows.length) return;
    setAsking({ selector, count: rows.length, unread: rows.filter((item) => !item.read).length });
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
      key: "kind", title: "Тип", width: 150, value: (item) => notificationKind(item.type).label, filter: true,
      render: (item) => {
        const kind = notificationKind(item.type);
        return <StatusChip tone={CHIP_TONE[kind.tone]}>{kind.label}</StatusChip>;
      },
    },
    {
      key: "title", title: "Событие", wrap: true, grow: true, value: (item) => `${item.title} ${item.body}`,
      render: (item) => <><strong className="notification-title">{item.title}</strong>{item.body && <span className="notification-body" title={item.body}>{item.body}</span>}</>,
    },
    {
      key: "link", title: "Куда", wrap: true, width: 240, maxWidth: 240, value: (item) => item.link?.label ?? "",
      render: (item) => item.link
        ? <button type="button" className="link-button notif-place" onClick={(event) => { event.stopPropagation(); follow(item); }}>{item.link.label} →</button>
        : <span className="muted">—</span>,
    },
    {
      key: "actions", title: "Действия", width: 150, value: () => "",
      render: (item) => <span className="row-actions" onClick={(event) => event.stopPropagation()}>
        {!item.read && <button type="button" className="link-button" disabled={busy} onClick={() => quietly(markRead([item.id]))}>Прочитано</button>}
        <button type="button" className="link-button danger-link" disabled={busy} onClick={() => item.read ? quietly(deleteOne(item.id)) : confirmDelete([item], { one: item.id })}>Удалить</button>
      </span>,
    },
  ], [busy]); // eslint-disable-line react-hooks/exhaustive-deps

  const readItems = items.filter((item) => item.read);

  return <section className="page notifications-page">
    <header className="page-head"><h1>Уведомления</h1><span className="page-count">{unread > 0 ? `${unread} непрочитанных` : "всё прочитано"}</span>
      {items.length > 0 && <div className="page-actions notifications-actions">
        {readItems.length > 0 && <button type="button" className="link-button danger-link" disabled={busy}
          onClick={() => confirmDelete(readItems, { scope: "read" })}>Удалить прочитанные ({readItems.length})</button>}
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
        { label: "Удалить отмеченные", run: async (rows) => confirmDelete(rows, { ids: rows.map((item) => item.id) }) },
      ]}
    />}
    {!loaded && !error && <div className="empty">Загрузка…</div>}
    {asking && <PageWindow label="Удалить уведомления" width={560} close={() => { if (!busy) setAsking(null); }}>
      <div className="panel notifications-confirm">
        <h2>Удалить {countLabel(asking.count, FORMS)}?</h2>
        <p>{asking.unread > 0
          ? `Среди них непрочитанных: ${asking.unread}. Удалённое не вернуть.`
          : "Удалённое не вернуть."}</p>
        <div className="form-actions">
          <button type="button" className="secondary" disabled={busy} onClick={() => setAsking(null)}>Отмена</button>
          <button type="button" className="primary danger" disabled={busy}
            onClick={() => { const { selector } = asking; setAsking(null); quietly("one" in selector ? deleteOne(selector.one) : deleteMany(selector)); }}>
            Удалить {countLabel(asking.count, FORMS)}
          </button>
        </div>
      </div>
    </PageWindow>}
  </section>;
}
