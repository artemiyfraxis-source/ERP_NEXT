import { useState, type FormEvent } from "react";
import { identityApi, type Principal } from "./api";

/** Вход по логину и паролю (owner 01.10.2026: «давай на логины перейдём» — the «choose yourself + PIN» list of #100 is
 *  gone). Logins and passwords are issued by `python -m app.modules.identity.issue_logins`; the e-mail works as a login
 *  too. The PIN endpoints stay on the server, the screen no longer offers them. */

const errorText = (reason: unknown) => (reason instanceof Error ? reason.message : "Не удалось войти");

export function LoginPage({ onLogin, onPin }: { onLogin: (principal: Principal) => void; /** На ТСД: назад ко входу по PIN. */ onPin?: () => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  return (
    <main className="login-wrap">
      <div className="login-card">
        <div className="logo-row"><strong className="wordmark">FRAXIS</strong><span className="div" /><span className="mod">ERP</span></div>
        <h1>Вход в систему</h1>
        <p className="sub">Управление производством Fraxis</p>
        <PasswordForm busy={busy} setBusy={setBusy} error={error} setError={setError} onLogin={onLogin} />
        {onPin && <button type="button" className="tsd-help-link" onClick={onPin}>Войти по PIN</button>}
      </div>
    </main>
  );
}

/** Фоновый 401 при открытой странице (аудит F07): вход поверх неё, страница с введёнными данными остаётся под
 *  непрозрачной подложкой — следующему за ПК её не видно, пока он не войдёт; другой сотрудник получает свой экран. */
export function SessionExpiredDialog({ onLogin }: { onLogin: (principal: Principal) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  return (
    <div className="login-wrap relogin-backdrop">
      <div className="login-card" role="dialog" aria-modal="true" aria-labelledby="relogin-title">
        <div className="logo-row"><strong className="wordmark">FRAXIS</strong><span className="div" /><span className="mod">ERP</span></div>
        <h1 id="relogin-title">Сессия истекла</h1>
        <p className="sub">Войдите снова — введённое на экране сохранится</p>
        <PasswordForm busy={busy} setBusy={setBusy} error={error} setError={setError} onLogin={onLogin} />
      </div>
    </div>
  );
}

/** Две вкладки на одном ПК (SHELL-04): в другой вкладке вошёл другой сотрудник, cookie у них общая. Эта вкладка не
 *  показывает прежнее имя и меню — экран под непрозрачной подложкой, пока не выбрано: продолжить как вошедший (экран
 *  откроется заново под него) или войти снова прежним (введённое сохранится; другая вкладка это заметит). */
export function SessionChangedDialog({ shown, current, onContinue, onLogin }: {
  /** Кого показывает эта вкладка. */
  shown: Principal;
  /** Кто вошёл сейчас. */
  current: Principal;
  onContinue: () => void;
  onLogin: (principal: Principal) => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [relogin, setRelogin] = useState(false);
  const shownName = shown.viewing?.viewer.name ?? shown.user.name;
  const currentName = current.viewing?.viewer.name ?? current.user.name;

  return (
    <div className="login-wrap relogin-backdrop">
      <div className="login-card" role="dialog" aria-modal="true" aria-labelledby="session-changed-title" aria-describedby="session-changed-text">
        <div className="logo-row"><strong className="wordmark">FRAXIS</strong><span className="div" /><span className="mod">ERP</span></div>
        <h1 id="session-changed-title">Вошёл другой сотрудник</h1>
        <p className="sub" id="session-changed-text">В этом браузере выполнен вход: <strong>{currentName}</strong>. Эта вкладка открыта под именем: <strong>{shownName}</strong>.</p>
        {/* No focus on «Продолжить как …»: a stray Enter must not hand this tab to another person. */}
        <button className="primary" onClick={onContinue}>Продолжить как {currentName}</button>
        {relogin
          ? <PasswordForm busy={busy} setBusy={setBusy} error={error} setError={setError} onLogin={onLogin} />
          : <button className="secondary" onClick={() => setRelogin(true)}>Войти снова как {shownName}</button>}
      </div>
    </div>
  );
}

type FormProps = {
  busy: boolean;
  setBusy: (busy: boolean) => void;
  error: string;
  setError: (error: string) => void;
  onLogin: (principal: Principal) => void;
};

function PasswordForm({ busy, setBusy, error, setError, onLogin }: FormProps) {
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      onLogin(await identityApi.login(login, password));
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit}>
      <label>Логин<input autoFocus autoComplete="username" value={login} onChange={(e) => setLogin(e.target.value)} required /></label>
      {/* «Показать пароль» (владелец 22.10): видно, что набрано, прежде чем нажать «Войти». */}
      <label>Пароль<span className="password-field">
        <input aria-label="Пароль" autoComplete="current-password" type={showPassword ? "text" : "password"} value={password} onChange={(e) => setPassword(e.target.value)} required />
        <button type="button" className="password-toggle" aria-pressed={showPassword} aria-label={showPassword ? "Скрыть пароль" : "Показать пароль"} onClick={() => setShowPassword((value) => !value)}>{showPassword ? "Скрыть" : "Показать"}</button>
      </span></label>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <button className="primary" disabled={busy}>{busy ? "Входим…" : "Войти"}</button>
    </form>
  );
}
