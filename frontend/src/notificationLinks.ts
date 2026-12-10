import { api, type NotificationItem } from "./api";
import { openPlace } from "./navigation";

/** Куда ведёт уведомление (SHELL-10): раздел, параметры адреса и слова ссылки — их присылает сервер
 *  (`/api/notifications`, поле `link`), уже выбрав место, которое этому человеку открыто; `null` — уведомление только
 *  сообщает. */
export type NotificationPlace = { section: string; params: Record<string, string>; label: string };
export type LinkedNotification = NotificationItem & { link?: NotificationPlace | null };
/** `unread` / `read` — по всему ящику, а не по показанным строкам: «Удалить прочитанные (N)» называет то, что удалит
 *  сервер. */
export type Inbox = { notifications: LinkedNotification[]; unread: number; read: number };
/** Что удалить: строку, отмеченные строки или все прочитанные. */
export type DeleteSelector = { one: string } | { ids: string[] } | { scope: "read" };

/** Открыть экран уведомления так же, как его открывает «Поиск по ERP». */
export function openNotificationPlace(place: NotificationPlace) {
  openPlace(place.section, place.params);
}

export const notificationsApi = {
  inbox: () => api<Inbox>("/api/notifications"),
  /** Непрочитанное сервер удаляет только с `confirm` — его ставит окно ERP, назвавшее, сколько их (SHELL-11). */
  remove: (selector: DeleteSelector, confirm = false) => {
    const params = new URLSearchParams();
    if ("one" in selector) {
      if (confirm) params.set("confirm", "true");
      return api<{ unread: number }>(`/api/notifications/${encodeURIComponent(selector.one)}${params.size ? `?${params}` : ""}`, { method: "DELETE" })
        .then((result) => ({ ...result, deleted: 1 }));
    }
    if ("scope" in selector) params.set("scope", selector.scope);
    else selector.ids.forEach((id) => params.append("id", id));
    if (confirm) params.set("confirm", "true");
    return api<{ deleted: number; unread: number }>(`/api/notifications?${params}`, { method: "DELETE" });
  },
};
