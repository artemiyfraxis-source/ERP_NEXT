import { useEffect, useState } from "react";
import { ApiError, failureText, warehouseApi, type AgentInstallCommand, type AgentKeyState, type AgentPc } from "./api";
import { PageWindow } from "./PageWindow";
import { useInstallsAgents } from "./rights";
import { formatServerDateTime } from "./serverTime";

/* Команда установки агента ПК — одна на все экраны, где она показана: «Установка сканера», «Снять с ВАЦ», «Настройка
   печати». Команда выпускается на один названный ПК и действует минуты; кому что можно, решает сервер. Список ПК с
   агентом и отметку «Стенд ВАЦ» видит администратор: переустановку на известном ПК выпускает только он. Не `<form>`:
   блок открывается и внутри форм экранов. */
const DEAD_KEY: Record<Exclude<AgentKeyState, "active">, string> = {
  expired: "истёк", revoked: "отозван", issuer_closed: "выпустивший сотрудник отключён", none: "нет ключа",
};
/** За сколько дней до конца срока ключ ПК выделяется. */
export const KEY_WARN_DAYS = 14;
const days = (count: number) => `${count} ${count % 10 === 1 && count % 100 !== 11 ? "день" : [2, 3, 4].includes(count % 10) && ![12, 13, 14].includes(count % 100) ? "дня" : "дней"}`;

/** Ключ ПК одной строкой: мёртвый — почему, живой — что с ним делать. */
function keyText(pc: AgentPc): { text: string; tone: string } {
  if (pc.key_state !== "active") return { text: DEAD_KEY[pc.key_state], tone: "tone-danger" };
  if (pc.unused && !pc.live) return { text: `ключ выдан, агент не выходил на связь — ${pc.repeatable ? "повторите команду на ПК" : "выпустите новую команду"}`, tone: "tone-warn" };
  return pc.old_key ? { text: "старый ключ — переустановите", tone: "tone-warn" } : { text: "действует", tone: "" };
}

function termText(pc: AgentPc): { text: string; tone: string } {
  const until = formatServerDateTime(pc.expires_at).split(" ")[0];
  if (pc.key_state !== "active" || pc.days_left === null) return { text: pc.key_state === "expired" ? until : "", tone: "" };
  if (pc.days_left <= KEY_WARN_DAYS) return { text: pc.days_left < 1 ? "истекает сегодня" : `истекает через ${days(pc.days_left)}`, tone: "tone-warn" };
  return { text: `до ${until}`, tone: "" };
}

export function AgentInstall() {
  const administrator = useInstallsAgents();
  const [name, setName] = useState("");
  const [bench, setBench] = useState(false);
  const [issued, setIssued] = useState<AgentInstallCommand | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [pcs, setPcs] = useState<AgentPc[]>([]);
  const [benchReady, setBenchReady] = useState(false);
  const [listError, setListError] = useState("");
  const [asked, setAsked] = useState(0);

  useEffect(() => {
    if (!administrator) return;
    let live = true;
    warehouseApi.agentPcs().then((answer) => {
      if (live) { setPcs(answer.pcs ?? []); setBenchReady(Boolean(answer.bench_ready)); setListError(""); }
    }, (reason) => {
      // 404 — прежний сервер, списка у него нет; всё остальное — сбой, и это не «ПК с агентом нет».
      if (live && !(reason instanceof ApiError && reason.status === 404)) setListError(failureText(reason, "Список ПК с агентом не загрузился"));
    });
    return () => { live = false; };
  }, [administrator, asked]);

  function change(next: { name?: string; bench?: boolean }) {
    if (next.name !== undefined) setName(next.name);
    if (next.bench !== undefined) setBench(next.bench);
    setIssued(null); setError(""); setCopied(false); // команда — на прежнее имя ПК
  }

  async function issue() {
    if (!name.trim()) { setError("Укажите имя ПК"); return; }
    setBusy(true); setError(""); setIssued(null); setCopied(false);
    try {
      setIssued(await warehouseApi.scanAgentInstallToken(name.trim(), bench));
    } catch (reason) {
      // Нет права сканирования — к кому идти; остальные отказы сервер объясняет сам («Это ПК стенда ВАЦ — …»).
      setError(reason instanceof ApiError && reason.status === 403 && reason.message.startsWith("Сканирование документов")
        ? "Команду установки выпускает администратор ERP — попросите его прислать её."
        : failureText(reason, "Не удалось выпустить команду установки"));
    } finally { setBusy(false); }
  }

  async function copy() {
    if (!issued) return;
    try { await navigator.clipboard.writeText(issued.command); setCopied(true); }
    catch { setError("Не удалось скопировать — выделите команду и скопируйте вручную"); }
  }

  return <div className="agent-install">
    <div className="agent-install-fields">
      <label>Имя ПК, на который ставится агент
        <input name="agent_pc_name" autoComplete="off" spellCheck={false} maxLength={63} value={name} disabled={busy}
          onChange={(event) => change({ name: event.target.value, ...(benchReady || listError ? {} : { bench: false }) })}
          onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void issue(); } }} />
      </label>
      <button type="button" className={issued ? "secondary" : "primary"} disabled={busy} onClick={() => void issue()}>
        {busy ? "Готовим команду…" : issued ? "Выпустить ещё раз" : "Выпустить команду"}</button>
    </div>
    <p className="muted">Имя — в Windows на том ПК: Параметры → Система → О системе → «Имя устройства».</p>
    {administrator && (benchReady || listError) && <label className="agent-install-bench">
      <input type="checkbox" checked={bench} disabled={busy} onChange={(event) => change({ bench: event.target.checked })} />
      Стенд ВАЦ: этот ПК управляет анализатором</label>}
    {error && <p className="error-banner" role="alert">{error}</p>}
    {issued && <>
      <p>Откройте PowerShell на ПК <b>{issued.pc_name ?? name.trim()}</b> и выполните команду (действует {issued.valid_minutes} мин, один раз, только на этом ПК):</p>
      {issued.key_kind === "vna-old" && <p className="warning-inline">Это ПК стенда ВАЦ, право стенда ещё не включено: он получит ключ прежнего вида на 90 дней. После включения права переустановите его.</p>}
      {issued.key_kind === "vna" && <p className="muted">Это ПК стенда ВАЦ: ключ получит право управлять анализатором.</p>}
      <code className="scan-agent-cmd" data-testid="scan-agent-command">{issued.command}</code>
      <p className="scan-agent-actions"><button type="button" className="primary" onClick={() => void copy()}>{copied ? "Скопировано" : "Копировать"}</button></p>
    </>}
    {administrator && listError && <p className="error-banner" role="alert">{listError} <button type="button" className="secondary small" onClick={() => { setListError(""); setAsked(asked + 1); }}>Повторить</button></p>}
    {administrator && pcs.length > 0 && <div className="table-wrap"><table className="grid compact agent-pcs" aria-label="ПК с агентом">
      <thead><tr><th>ПК с агентом</th><th>Связь</th><th>Версия</th><th>Ключ</th><th>Срок ключа</th><th className="grow" /></tr></thead>
      <tbody>{pcs.map((pc, index) => {
        const key = keyText(pc), term = termText(pc);
        return <tr key={`${pc.pc}/${index}`}>
          <td><b>{pc.pc}</b></td>
          <td>{pc.live ? "на связи" : pc.key_state === "active" ? "не на связи" : `не на связи: ${pc.key_state === "none" ? "нет ключа" : `ключ ${pc.key_state === "revoked" ? "отозван" : pc.key_state === "expired" ? "истёк" : "не принимается"}`}`}</td>
          <td className="num">{pc.version}</td>
          <td><span className={key.tone || undefined}>{key.text}</span></td>
          <td><span className={term.tone || undefined}>{term.text}</span></td>
          <td className="grow">{!pc.reinstall
            ? <span className="muted">ПК стенда ВАЦ: переустановка — после включения права</span>
            : <button type="button" className="secondary small" aria-label={`Переустановить на ${pc.pc}`} disabled={busy} onClick={() => change({ name: pc.pc, bench: pc.bench })}>Переустановить</button>}</td>
        </tr>;
      })}</tbody>
    </table></div>}
  </div>;
}

/** Окно с командой установки — на месте окна, из которого его открыли. */
export function AgentInstallWindow({ close }: { close: () => void }) {
  return <PageWindow label="Установка агента на ПК" close={close} size="m" replace initialFocus="[name=agent_pc_name]">
    <div className="panel scan-agent">
      <h2>Установка агента на ПК</h2>
      <AgentInstall />
      <p className="scan-agent-actions"><button type="button" className="secondary" onClick={close}>Закрыть</button></p>
    </div>
  </PageWindow>;
}
