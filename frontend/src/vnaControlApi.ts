import { api } from "./api";
import type { VnaWeeklyValues } from "./vnaBenchApi";

/* Контрольный переход ВАЦ и его эталонная кривая (СТО ФРАК-002, проект изм. 3, 14.1, 14.3, 14.4). Кривую снимают на рабочем месте, а назначает
   переход и утверждает кривую суперадминистратор — с причиной, в карточке ВАЦ. Сервер — `workflows/vna_control_api.py`. */

/** Решение суперадминистратора: ему — открыто, администратору — кого просить, остальным (null) кнопки нет. */
export type VnaDecision = { allowed: boolean; refusal: string } | null;
/** Причина решения о проверках ВАЦ: короче или длиннее сервер не примет (`vna_control_standard.decision_reason`). */
export const DECISION_REASON = { label: "Причина", min: 10, max: 500 };

export interface VnaControlAdapter {
  appointment: string;
  version: number;
  id: string;
  number: string;
  name: string;
  serial_number: string;
  appointed_at: string;
  appointed_by: string;
  reason: string;
  /** Почему им сейчас не проверить: его карточка с тех пор изменилась или ресурс исчерпан. */
  problems: string[];
}

export interface VnaReferenceCurve extends VnaWeeklyValues {
  id: string;
  approved_at: string;
  approved_by: string;
  reason: string;
  measured_at: string | null;
  measured_by: string | null;
  /** Разъёмы портов 1 и 2, на которых она снята: «3,5 мм вилка, штырь (ВО.007)». */
  ports: string[];
  file: { id: string; name: string };
}

/** Снятая кривая, которую ещё не утвердили: второе подключение против первого, третье — против их среднего, новая кривая — против
 *  действующей. `problem` — почему утвердить сейчас нельзя. */
export interface VnaWaitingCurve {
  series: string;
  measured_at: string;
  measured_by: string;
  second: VnaWeeklyValues;
  third: VnaWeeklyValues;
  change: VnaWeeklyValues | null;
  problem: string;
  /** Сколько раз кривую снимали до этой, после действующей; прежний сервер не говорит. */
  before?: VnaCurveAttempts;
}

/** Съёмки до той, что ждёт: брошены незаконченными, подключения разошлись, сняты целиком и всё же пересняты. */
export interface VnaCurveAttempts { abandoned: number; disagreed: number; replaced: number }

/** Прежнее назначение или прежняя кривая: с какого по какое, кто и почему. */
export interface VnaControlPast {
  what: "adapter" | "curve";
  number: string;
  since: string;
  until: string;
  by: string;
  reason: string;
  closed_by: string;
  closed_reason: string | null;
}

export interface VnaControlView {
  instrument_id: string;
  applicable: boolean;
  /** «Пределы предварительные — до сверки на стенде»; пусто — уже нет. */
  limits_note: string;
  adapter: VnaControlAdapter | null;
  curve: VnaReferenceCurve | null;
  waiting: VnaWaitingCurve | null;
  appoint: VnaDecision;
  approve: VnaDecision;
  history: VnaControlPast[];
}

/** То же для рабочего места и почему еженедельную проверку или съёмку кривой в этом сеансе не начать; пусто — можно. */
export interface VnaBenchControl extends VnaControlView { compare_problem: string; reference_problem: string }

export interface VnaControlCandidate {
  id: string;
  number: string;
  name: string;
  serial_number: string;
  current: boolean;
  problems: string[];
}

const card = (instrumentId: string) => `/api/production/instruments/${encodeURIComponent(instrumentId)}`;
const decide = (path: string, body: unknown) => api<VnaControlView>(path, { method: "POST", body: JSON.stringify(body) });

export const vnaControlApi = {
  get: (instrumentId: string) => api<VnaControlView>(`${card(instrumentId)}/control-adapter`),
  candidates: (instrumentId: string) => api<{ candidates: VnaControlCandidate[] }>(`${card(instrumentId)}/control-adapter/candidates`),
  /** `seen` — назначение, которое было на экране: другое с тех пор — сервер откажет, а не заменит чужое. */
  appoint: (instrumentId: string, adapterId: string, reason: string, seen: VnaControlAdapter | null) =>
    decide(`${card(instrumentId)}/control-adapter`, { adapter_id: adapterId, reason, current: seen && { id: seen.appointment, version: seen.version } }),
  approve: (instrumentId: string, series: string, reason: string, seen: VnaReferenceCurve | null) =>
    decide(`${card(instrumentId)}/reference-curve`, { series, reason, current: seen?.id ?? null }),
  bench: () => api<VnaBenchControl>("/api/production/vna-bench/control"),
};
