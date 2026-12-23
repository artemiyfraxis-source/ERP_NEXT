import { Component, type ErrorInfo, type ReactNode } from "react";
import { wallParts } from "./serverTime";

// After a release the server holds only the new build's hashed chunks: a tab opened before it gets 404 for the
// section it opens next, the lazy import rejects and React unmounts everything — a white page, menu included
// (audit SHELL-01, 08.12.2026). A section that did not open holds nothing typed: reload it once onto the new build;
// a second failure within a minute shows the message.
const RELOAD_KEY = "erp.staleBuildReloadAt";
const RELOAD_GUARD_MS = 60_000;
/** Fired on window when a chunk of an older build failed: UpdateBanner reloads the tab once it is safe. */
export const STALE_BUILD_EVENT = "erp:stale-build";

const CHUNK_ERROR = /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|Unable to preload CSS/i;

export function isChunkLoadError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error ?? "");
  return CHUNK_ERROR.test(message);
}

/** Reload the page unless this tab already did so in the last minute; true when a reload was started. */
export function reloadOnceForStaleBuild(now = Date.now(), reload: () => void = () => window.location.reload()): boolean {
  try {
    const last = Number(window.sessionStorage.getItem(RELOAD_KEY));
    if (last && now - last >= 0 && now - last < RELOAD_GUARD_MS) return false;
    window.sessionStorage.setItem(RELOAD_KEY, String(now));
  } catch {
    return false;  // no storage → no guard against a loop: leave it to the message and its button
  }
  reload();
  return true;
}

/** Vite reports any failed chunk as `vite:preloadError` — also an `import()` inside a button handler (generator,
 *  drawing preview) where the user may have typed a form. Never reload here and never preventDefault: the caller's
 *  own `catch` shows its error; the tab only learns that a newer build exists and reloads when that is safe. */
export function watchStaleBuild(target: Window = window): () => void {
  const listener = (event: Event) => {
    console.error("ERP: часть приложения не загрузилась — на сервере новая версия", (event as Event & { payload?: unknown }).payload);
    target.dispatchEvent(new Event(STALE_BUILD_EVENT));
  };
  target.addEventListener("vite:preloadError", listener);
  return () => target.removeEventListener("vite:preloadError", listener);
}

type Props = { children: ReactNode; resetKey?: string };
type State = { error: unknown; at: Date | null };

const pad = (value: number) => String(value).padStart(2, "0");
/** «22.12 15:05:30» по часам цеха — так же, как время в журналах сервера. */
const stamp = (at: Date) => {
  const p = wallParts(at);
  return `${pad(p.day)}.${pad(p.month)} ${pad(p.hour)}:${pad(p.minute)}:${pad(p.second)}`;
};

// Wraps the routed content inside the frame: the menu stays, the section shows why it is empty. Inner boundaries
// (the harness editor's) catch their own errors first; this one only gets what would otherwise blank the app.
export class SectionErrorBoundary extends Component<Props, State> {
  state: State = { error: null, at: null };

  static getDerivedStateFromError(error: unknown): State {
    return { error, at: new Date() };
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    console.error("ERP: раздел не открылся", error, info.componentStack);
    if (isChunkLoadError(error)) reloadOnceForStaleBuild();
  }

  componentDidUpdate(previous: Props) {
    if (this.state.error && previous.resetKey !== this.props.resetKey) this.setState({ error: null, at: null });
  }

  render() {
    const { error, at } = this.state;
    if (!error) return this.props.children;
    if (isChunkLoadError(error)) {
      return (
        <section className="page section-error">
          <p className="error-banner" role="alert">Раздел не открылся. Обновите страницу.</p>
          <button type="button" className="primary" onClick={() => window.location.reload()}>Обновить страницу</button>
        </section>
      );
    }
    // A bug in the section: a reload would crash again — the technical department needs the time to find it in the log.
    return (
      <section className="page section-error">
        <p className="error-banner" role="alert">
          Раздел не открылся из-за ошибки. Сообщите в техотдел{at ? ` — время ошибки ${stamp(at)}` : ""}.
        </p>
        <button type="button" className="secondary" onClick={() => window.location.reload()}>Обновить страницу</button>
      </section>
    );
  }
}
