import { useEffect, useMemo, useRef, useState } from "react";
import { identityApi, operationsApi } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { countLabel, formatDate } from "./format";
import { NOTIFICATIONS_CHANGED } from "./NotificationBell";
import { notificationKind, type NotificationTone } from "./notificationLabels";
import { notificationsApi, openNotificationPlace, type DeleteSelector, type LinkedNotification } from "./notificationLinks";
import { PageWindow } from "./PageWindow";
import { RowActionMenu } from "./RowActionMenu";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import "./notifications.css";

type NotificationItem = LinkedNotification;
const FORMS = ["уведомление", "уведомления", "уведомлений"] as const;

const CHIP_TONE: Record<NotificationTone, Tone> = { ok: "success", warn: "warning", danger: "danger", info: "info", neutral: "neutral" };

function deletedText(count: number) {
  return count > 0 ? `Удалено уведомлений: ${count}` : "Удалять нечего";
}

/** Список — чтобы пробежать глазами (SH-14): строка уведомления — одна строка таблицы, тело в ней — одной строкой
 *  с «…». Весь текст — в подсказке и в окне «Весь текст» (меню «⋯» строки; на планшете подсказки нет). */
function oneLine(body: string) {
  return body.replace(/\s*\n+\s*/g, " ").trim();
}

/** «Открыть 591К.3 в «Приёмке с производства»» → «в «Приёмке с производства»»: в ячейке — куда, всё — в подсказке. */
function placeShort(label: string) {
  const [, where = ""] = label.split(/ (?=в «)/);
  return where || label;
}

export function NotificationsPage() {
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [unread, setUnread] = useState(0);
  // Прочитанных во всём ящике (сервер), а не среди показанных строк: столько удалит «Удалить прочитанные».
  const [readTotal, setReadTotal] = useState(0);
  // Уведомление, открытое целиком в окне «Весь текст».
  const [reading, setReading] = useState<NotificationItem | null>(null);
  // Отметка «прочитано» окна «Весь текст», которая ждёт конца идущего действия, и её ошибка — в самом окне.
  const pendingRead = useRef<string | null>(null);
  const [readingError, setReadingError] = useState("");
  // «Смотреть как сотрудник»: сервер отказывает любой записи (403) — кнопки записи выключены заранее, чтение не пишет.
  const [viewing, setViewing] = useState(false);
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
    identityApi.me().then((principal) => setViewing(Boolean(principal.viewing)), () => undefined);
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

  /** Весь текст — в окне; прочитал — значит прочитано. Идёт другое действие — отметка ждёт его конца (эффект ниже). */
  function readAll(item: NotificationItem) {
    setReading(item);
    setReadingError("");
    pendingRead.current = item.read || viewing ? null : item.id;
  }

  useEffect(() => {
    const id = pendingRead.current;
    if (!id || busy) return;
    pendingRead.current = null;
    markRead([id]).catch((reason: unknown) => setReadingError(
      `Не удалось отметить прочитанным: ${reason instanceof Error ? reason.message : "нет ответа ERP"}`));
  }, [busy, reading]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Строка ведёт к делу: открыть его экран, уведомление — прочитано. */
  function follow(item: NotificationItem) {
    if (!item.link) return;
    if (!item.read && !viewing) quietly(markRead([item.id]));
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
      key: "title", title: "Событие", grow: true, value: (item) => `${item.title} ${item.body}`,
      render: (item) => <span className="notif-line" title={item.body ? `${item.title}\n${item.body}` : item.title}>
        <strong className="notification-title">{item.title}</strong>
        {item.body && <span className="notification-body">{oneLine(item.body)}</span>}
      </span>,
    },
    {
      key: "link", title: "Куда", width: 190, value: (item) => item.link?.label ?? "",
      // Одна строка «в «Заявках» →»: куда ведёт, полностью — в подсказке и для чтения с экрана.
      render: (item) => {
        if (!item.link) return <span className="muted">—</span>;
        return <button type="button" className="link-button notif-place" aria-label={item.link.label} title={item.link.label}
          onClick={(event) => { event.stopPropagation(); follow(item); }}>{placeShort(item.link.label)} →</button>;
      },
    },
    {
      key: "actions", title: "", width: 44, value: () => "", export: false,
      // «Весь текст» открывается и во время другого действия (отметка подождёт); запись — нет.
      render: (item) => <RowActionMenu label={`Действия: ${item.title}`} items={[
        { label: "Весь текст", run: () => readAll(item) },
        ...(item.read ? [] : [{ label: "Прочитано", disabled: busy || viewing, run: () => quietly(markRead([item.id])) }]),
        { label: "Удалить", danger: true, disabled: busy || viewing, run: () => askDelete([item], { one: item.id }) },
      ]} />,
    },
  ], [busy, readTotal, viewing]); // eslint-disable-line react-hooks/exhaustive-deps

  return <section className="page notifications-page">
    <header className="page-head"><h1>Уведомления</h1><span className="page-count">{unread > 0 ? `${unread} непрочитанных` : "всё прочитано"}</span>
      {items.length > 0 && <div className="page-actions notifications-actions">
        {readTotal > 0 && <button type="button" className="link-button danger-link" disabled={busy || viewing}
          onClick={() => askDelete([], { scope: "read" })}>Удалить прочитанные ({readTotal})</button>}
        {unread > 0 && <button type="button" className="secondary" disabled={busy || viewing} onClick={() => quietly(markRead())}>Прочитать все</button>}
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
        { label: "Прочитано", disabled: (rows) => viewing || rows.every((item) => item.read), run: (rows) => markRead(rows.map((item) => item.id)) },
        { label: "Удалить отмеченные", disabled: () => viewing, run: async (rows) => askDelete(rows, { ids: rows.map((item) => item.id) }) },
      ]}
    />}
    {!loaded && !error && <div className="empty">Загрузка…</div>}
    {reading && <PageWindow label={reading.title} size="m" close={() => setReading(null)}>
      <div className="panel notifications-text">
        <h2>{reading.title}</h2>
        <p className="notifications-text-meta">
          <StatusChip tone={CHIP_TONE[notificationKind(reading.type).tone]}>{notificationKind(reading.type).label}</StatusChip>
          <span>{formatDate(reading.created_at)}</span>
        </p>
        {reading.body ? <p className="notification-body-full">{reading.body}</p> : <p className="muted">Текста нет.</p>}
        {readingError && <div className="error-banner" role="alert">{readingError}</div>}
        <div className="form-actions">
          <button type="button" className="link-button danger-link" disabled={busy || viewing}
            onClick={() => { const item = items.find((row) => row.id === reading.id) ?? reading; setReading(null); askDelete([item], { one: item.id }); }}>Удалить</button>
          <button type="button" className="secondary" onClick={() => setReading(null)}>Закрыть</button>
          {reading.link && <button type="button" className="primary"
            onClick={() => { const item = reading; setReading(null); follow(item); }}>{reading.link.label} →</button>}
        </div>
      </div>
    </PageWindow>}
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
