import { api } from "./api";

/** Чего ждёт одна строка набираемой заявки (`GET /api/issues/shortage`): склад роздан один раз на все проекты по сроку. */
export interface ShortageLine {
  request_id: string;
  line_id: string;
  /** Одна деталь во всех заявках: артикул, размер, единица и цвет. На экран не выводится. */
  item: string;
  article: string;
  name: string;
  /** Цвет, который называет строка; «» — не называет. */
  colour: string;
  unit: string;
  quantity: string;
}

export const readShortage = (signal?: AbortSignal) => api<{ lines?: ShortageLine[] }>("/api/issues/shortage", { signal });
