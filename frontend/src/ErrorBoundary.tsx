import { Component, type ErrorInfo, type ReactNode } from "react";

// After a release the server holds only the new build's hashed chunks: a tab opened before it gets 404 for the
// section it opens next, the lazy import rejects and React unmounts everything — a white page, menu included
// (audit SHELL-01, 08.12.2026). Reload once onto the new build; a second failure within a minute shows the message.
const RELOAD_KEY = "erp.staleBuildReloadAt";
const RELOAD_GUARD_MS = 60_000;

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

/** Vite reports a failed chunk of a lazy section as `vite:preloadError`; the error still reaches the boundary. */
export function installStaleBuildReload(target: Window = window, reload?: () => void) {
  target.addEventListener("vite:preloadError", (event) => {
    console.error("ERP: раздел не загрузился (устаревшая сборка?)", (event as Event & { payload?: unknown }).payload);
    reloadOnceForStaleBuild(Date.now(), reload);
  });
}

type Props = { children: ReactNode; resetKey?: string };

// Wraps the routed content inside the frame: the menu stays, the section shows why it is empty. Inner boundaries
// (the harness editor's) catch their own errors first; this one only gets what would otherwise blank the app.
export class SectionErrorBoundary extends Component<Props, { error: unknown }> {
  state = { error: null as unknown };

  static getDerivedStateFromError(error: unknown) {
    return { error };
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    console.error("ERP: раздел не открылся", error, info.componentStack);
    if (isChunkLoadError(error)) reloadOnceForStaleBuild();
  }

  componentDidUpdate(previous: Props) {
    if (this.state.error && previous.resetKey !== this.props.resetKey) this.setState({ error: null });
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <section className="page">
        <p className="error-banner" role="alert">Раздел не открылся. Обновите страницу.</p>
        <button type="button" className="primary" onClick={() => window.location.reload()}>Обновить страницу</button>
      </section>
    );
  }
}
