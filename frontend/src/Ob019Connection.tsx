import { EMPTY, formatMoment } from "./format";
import { PULT_OPEN } from "./machineControlApi";
import type { MachineCard } from "./machinesApi";

/** Последняя группа карточки ОБ.019 — «Подключение»: то, что нужно инженеру и не нужно оператору (ПК, адрес, версия
 *  агента, последние сигналы, сырой текст ошибки агента). Лицо карточки этих слов не повторяет. */
export function Ob019Connection({ card }: { card: MachineCard }) {
  const plain = (value: string | null | undefined) => (value ? value : EMPTY);
  const raw = card.error_raw ?? (card.error && card.error !== card.link.text && card.error !== PULT_OPEN ? card.error : "");
  const head = [card.pc ? `ПК ${card.pc}` : "", card.ip, card.bridge_version ? `агент ${card.bridge_version}` : ""].filter(Boolean).join(", ");
  return <div className="ob019-body ob019-connection">
    <details className="machine-extra">
      <summary>Подключение<span className="fold-sum"> · {head || "нет данных"}{raw ? " · есть ошибка агента" : ""}</span></summary>
      <dl className="machine-summary" aria-label="Подключение">
        <div><dt>ПК</dt><dd>{plain(card.pc)}</dd></div>
        <div><dt>Адрес</dt><dd>{plain(card.ip)}</dd></div>
        <div><dt>Агент</dt><dd>{plain(card.bridge_version)}</dd></div>
        {card.channel && <div><dt>Обмен с сервером</dt><dd>{card.channel.text}</dd></div>}
        <div><dt>Связь</dt><dd>{card.link.text === PULT_OPEN ? "порт станка занят пультом на ПК" : card.link.text}</dd></div>
        <div><dt>Сигнал ПК</dt><dd>{card.reported_at ? formatMoment(card.reported_at) : "ещё не было"}</dd></div>
        <div><dt>Станок отвечал</dt><dd>{card.plc_seen_at ? formatMoment(card.plc_seen_at) : "ещё не было"}</dd></div>
      </dl>
      {raw && <p className="ob019-raw"><span className="machine-muted">Последняя ошибка агента: </span><code>{raw}</code></p>}
    </details>
  </div>;
}
