import { useEffect, useState } from "react";
import { ApiError, failureText, warehouseApi, type AgentInstallCommand, type AgentPc } from "./api";
import { PageWindow } from "./PageWindow";
import { useInstallsAgents } from "./rights";

/* Команда установки агента ПК — одна на все экраны, где она показана: «Установка сканера», «Снять с ВАЦ», «Настройка
   печати». Команда выпускается на один названный ПК и действует минуты; кому что можно, решает сервер. Список ПК с
   агентом и отметку «Стенд ВАЦ» видит администратор: переустановку на известном ПК выпускает только он. Не `<form>`:
   блок открывается и внутри форм экранов. */
export function AgentInstall() {
  const administrator = useInstallsAgents();
  const [name, setName] = useState("");
  const [bench, setBench] = useState(false);
  const [issued, setIssued] = useState<AgentInstallCommand | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [pcs, setPcs] = useState<AgentPc[]>([]);

  useEffect(() => {
    if (!administrator) return;
    let live = true;
    // Прежний сервер списка ПК не присылает: окно просто без него.
    warehouseApi.scanAgents().then((answer) => { if (live) setPcs(answer.pcs ?? []); }, () => undefined);
    return () => { live = false; };
  }, [administrator]);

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
      setError(reason instanceof ApiError && reason.status === 403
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
          onChange={(event) => change({ name: event.target.value })}
          onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void issue(); } }} />
      </label>
      <button type="button" className={issued ? "secondary" : "primary"} disabled={busy} onClick={() => void issue()}>
        {busy ? "Готовим команду…" : issued ? "Выпустить ещё раз" : "Выпустить команду"}</button>
    </div>
    <p className="muted">Имя — в Windows на том ПК: Параметры → Система → О системе → «Имя устройства».</p>
    {administrator && <label className="agent-install-bench">
      <input type="checkbox" checked={bench} disabled={busy} onChange={(event) => change({ bench: event.target.checked })} />
      Стенд ВАЦ: этот ПК управляет анализатором</label>}
    {error && <p className="error-banner" role="alert">{error}</p>}
    {issued && <>
      <p>Откройте PowerShell на ПК <b>{issued.pc_name ?? name.trim()}</b> и выполните команду (действует {issued.valid_minutes} мин, один раз, только на этом ПК):</p>
      <code className="scan-agent-cmd" data-testid="scan-agent-command">{issued.command}</code>
      <p className="scan-agent-actions"><button type="button" className="primary" onClick={() => void copy()}>{copied ? "Скопировано" : "Копировать"}</button></p>
    </>}
    {administrator && pcs.length > 0 && <div className="table-wrap"><table className="grid compact" aria-label="ПК с агентом">
      <thead><tr><th>ПК с агентом</th><th>Связь</th><th>Версия</th><th className="grow">Ключ</th><th /></tr></thead>
      <tbody>{pcs.map((pc, index) => <tr key={`${pc.pc}/${index}`}>
        <td><b>{pc.pc}</b></td>
        <td>{pc.live ? "на связи" : "нет связи"}</td>
        <td className="num">{pc.version}</td>
        <td className="grow">{pc.old_key ? <span className="tone-warn">старый ключ — переустановите</span> : "действует"}</td>
        <td><button type="button" className="secondary small" aria-label={`Переустановить на ${pc.pc}`} disabled={busy} onClick={() => change({ name: pc.pc })}>Переустановить</button></td>
      </tr>)}</tbody>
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
