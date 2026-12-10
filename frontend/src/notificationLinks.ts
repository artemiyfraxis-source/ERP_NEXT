import { openPlace } from "./navigation";
import type { NotificationItem } from "./api";

/** Куда ведёт уведомление (SHELL-10): раздел, параметры адреса и слова ссылки — их присылает сервер
 *  (`/api/notifications`, поле `link`); `null` — уведомление только сообщает. */
export type NotificationPlace = { section: string; params: Record<string, string>; label: string };
export type LinkedNotification = NotificationItem & { link?: NotificationPlace | null };

/** Открыть экран уведомления так же, как его открывает «Поиск по ERP». */
export function openNotificationPlace(place: NotificationPlace) {
  openPlace(place.section, place.params);
}
