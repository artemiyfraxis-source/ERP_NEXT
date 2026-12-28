import { Component, type ErrorInfo, type ReactNode } from "react";
import { READ_DEADLINE_MS } from "./api";
import { hasUnsentDrafts } from "./formDrafts";
import { wallParts } from "./serverTime";

// After a release the server holds only the new build's hashed chunks: a tab opened before it gets 404 for the
// section it opens next, the lazy import rejects and React unmounts everything — a white page, menu included
// (audit SHELL-01, 08.12.2026). A section that did not open holds nothing typed: reload it once onto the new build —
// only when the server answers (offline the browser's own error page would replace the ERP) and no unsent form of
// another section waits in the shell. Otherwise, and on a second failure within a minute, the message and its button.
const RELOAD_KEY = "erp.staleBuildReloadAt";
const RELOAD_GUARD_MS = 60_000;
/** Fired on window when a chunk of an older build failed: UpdateBanner reloads the tab once it is safe. */
export const STALE_BUILD_EVENT = "erp:stale-build";

// The last two: the legacy bundle (ТСД, Chrome 70) loads through SystemJS — #3 the script, #7 the fetch failed.
const CHUNK_ERROR = /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|Unable to preload CSS|systemjs\/blob\/main\/docs\/errors\.md#[37](?!\d)/i;

let runningBuild: string | null = null;
/** The build this tab runs — UpdateBanner read it from `/version.json` when the page opened. */
export function rememberBuild(version: string) { runningBuild = version; }

export type ServerBuild = "down" | "same" | "new";
/** Why a chunk did not load: the server is silent, it still serves this tab's build, or a newer one (also when it cannot
 *  be told apart: no `version.json`). */
export async function askServerBuild(): Promise<ServerBuild> {
  // A hung connection (not a dropped one) would keep «Загрузка…» until the browser's own timeout: a read's usual
  // deadline, and no answer by then is no answer.
  const abort = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const expired = new Promise<ServerBuild>((resolve) => {
    timer = setTimeout(() => { abort.abort(); resolve("down"); }, READ_DEADLINE_MS);
  });
  try {
    return await Promise.race([readServerBuild(abort.signal), expired]);
  } finally {
    clearTimeout(timer);
  }
}

async function readServerBuild(signal: AbortSignal): Promise<ServerBuild> {
  try {
    const response = await fetch("/version.json", { cache: "no-store", signal });
    if (response.status >= 500) return "down";
    const body = response.ok ? await response.json().catch(() => null) as { version?: unknown } | null : null;
    return runningBuild !== null && body?.version === runningBuild ? "same" : "new";
  } catch {
    return "down";
  }
}

const CHUNK_TEXT: Record<ServerBuild, string> = {
  new: "Вышла новая версия — обновите страницу",
  same: "Раздел не загрузился. Обновите страницу.",
  down: "Раздел не загрузился: ERP не отвечает. Когда связь вернётся, откройте раздел ещё раз или обновите страницу.",
};

/** A chunk that was not asked for: there is no connection (lazySection). */
export class ChunkNotRequested extends Error {
  constructor() { super("Кусок сборки не запрошен: нет связи с ERP"); }
}

/** Sections whose load failed: they ask again the next time they are opened (lazySection fills it). */
export const renewOnNextOpen = new Set<() => void>();

export function isChunkLoadError(error: unknown): boolean {
  if (error instanceof ChunkNotRequested) return true;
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

type Props = { children: ReactNode; resetKey?: string;
  /** The message stands inside this (a window's own frame). */
  frame?: (content: ReactNode) => ReactNode;
  /** A part of a screen (lazySection `LazyPart`): never reloads the page by itself — what was typed around it stays. */
  keepPage?: boolean };
type State = { error: unknown; at: Date | null; build: ServerBuild | null; unsent: boolean };
const NO_ERROR: State = { error: null, at: null, build: null, unsent: false };
const UNSENT_TEXT = "Есть неотправленный ввод: при обновлении страницы он может пропасть. Сначала вернитесь в тот раздел и сохраните его.";

const pad = (value: number) => String(value).padStart(2, "0");
/** «22.12 15:05:30» по часам цеха — так же, как время в журналах сервера. */
const stamp = (at: Date) => {
  const p = wallParts(at);
  return `${pad(p.day)}.${pad(p.month)} ${pad(p.hour)}:${pad(p.minute)}:${pad(p.second)}`;
};

// Wraps the routed content inside the frame: the menu stays, the section shows why it is empty. Inner boundaries
// (the harness editor's) catch their own errors first; this one only gets what would otherwise blank the app.
export class SectionErrorBoundary extends Component<Props, State> {
  state: State = NO_ERROR;
  private alive = false;

  static getDerivedStateFromError(error: unknown): State {
    return { error, at: new Date(), build: null, unsent: false };
  }

  componentDidMount() { this.alive = true; }

  componentWillUnmount() { this.alive = false; }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    console.error("ERP: раздел не открылся", error, info.componentStack);
    if (!isChunkLoadError(error)) return;
    // Only now, with the error on screen: renewed on the rejection itself, React's retry of the suspended tree would
    // ask for the chunk again and again.
    renewOnNextOpen.forEach((renew) => renew());
    renewOnNextOpen.clear();
    // The warning stands next to the button from the start, before the server has answered.
    this.setState({ unsent: hasUnsentDrafts() });
    void askServerBuild().then((build) => {
      // Another section was opened meanwhile: the late answer neither writes there nor reloads.
      if (!this.alive || this.state.error !== error) return;
      const unsent = hasUnsentDrafts();
      this.setState({ build, unsent });
      if (build !== "down" && !unsent && !this.props.keepPage) reloadOnceForStaleBuild();
    });
  }

  componentDidUpdate(previous: Props) {
    if (this.state.error && previous.resetKey !== this.props.resetKey) this.setState(NO_ERROR);
  }

  render() {
    const { error, at, build, unsent } = this.state;
    if (!error) return this.props.children;
    const frame = this.props.frame ?? ((content: ReactNode) => content);
    // Inside a window the frame brings its own margins: `.page` is for a section.
    const box = this.props.frame ? "section-error" : "page section-error";
    if (isChunkLoadError(error)) {
      return frame(
        <section className={box}>
          {/* Until the server answers: the reason is not yet known. */}
          {build ? <p className="error-banner" role="alert">{CHUNK_TEXT[build]}</p> : <p className="empty">Загрузка…</p>}
          {unsent && <p className="warning-inline" role="alert">{UNSENT_TEXT}</p>}
          <button type="button" className={unsent ? "secondary" : "primary"} onClick={() => window.location.reload()}>Обновить страницу</button>
        </section>,
      );
    }
    // A bug in the section: a reload would crash again — the technical department needs the time to find it in the log.
    return frame(
      <section className={box}>
        <p className="error-banner" role="alert">
          Раздел не открылся из-за ошибки. Сообщите в техотдел{at ? ` — время ошибки ${stamp(at)}` : ""}.
        </p>
        <button type="button" className="secondary" onClick={() => window.location.reload()}>Обновить страницу</button>
      </section>,
    );
  }
}
