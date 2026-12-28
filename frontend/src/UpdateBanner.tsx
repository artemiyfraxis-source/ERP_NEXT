import { useEffect, useRef, useState } from "react";
import { askServerBuild, rememberBuild, STALE_BUILD_EVENT } from "./ErrorBoundary";
import { hasUnsentDrafts } from "./formDrafts";
import { formatServerDateTime, parseServerTime } from "./serverTime";

// /version.json lies next to the built site: the server image writes it (frontend/scripts/write-version.mjs, `news`
// empty), the local auto-update (scripts/update-local.ps1) adds the PRs merged since the previous update. Open tabs
// poll it; a new version reloads the tab once that is safe, and after the reload a quiet banner lists what changed
// (only when `news` is not empty). No version.json (dev server) — nothing happens.
export type SiteVersion = { version: string; date?: string; news?: string[] };

export const VERSION_URL = "/version.json";
const SEEN_KEY = "erp.seenVersion";
const POLL_MS = 60_000;
const IDLE_MS = 120_000;

async function fetchVersion(): Promise<SiteVersion | null> {
  try {
    const response = await fetch(VERSION_URL, { cache: "no-store" });
    if (!response.ok) return null;
    const body = (await response.json()) as SiteVersion;
    return typeof body?.version === "string" ? body : null;
  } catch {
    return null;
  }
}

function readSeen(): string | null {
  try { return window.localStorage.getItem(SEEN_KEY); } catch { return null; }
}

function writeSeen(version: string) {
  try { window.localStorage.setItem(SEEN_KEY, version); } catch { /* private mode: the banner just shows again */ }
}

// Typing into a field or a recent click/keypress means the user is working: do not reload under them.
function isEditing(): boolean {
  const active = document.activeElement;
  if (!active) return false;
  const tag = active.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (active as HTMLElement).isContentEditable;
}

// Writes (POST/PUT/PATCH/DELETE) on their way: a reload would leave their result unknown. Reads are safe to cut.
let writesInFlight = 0;
function countWrites(): () => void {
  const original = window.fetch;
  const counting: typeof window.fetch = (input, init) => {
    const method = (init?.method ?? (input instanceof Request ? input.method : "GET")).toUpperCase();
    if (method === "GET" || method === "HEAD") return original.call(window, input, init);
    writesInFlight += 1;
    return original.call(window, input, init).finally(() => { writesInFlight -= 1; });
  };
  window.fetch = counting;
  return () => { if (window.fetch === counting) window.fetch = original; };
}

type Waiting = "window" | "input" | "idle";
// What keeps a pending reload from happening now: an open window (a form inside, maybe half typed — owner's
// operators read a paper between fields), a focused field, an unsent form draft, a write on its way; otherwise just not idle yet.
function reloadBlocker(): Exclude<Waiting, "idle"> | null {
  if (document.querySelector("[data-page-window]")) return "window";
  if (isEditing() || writesInFlight > 0 || hasUnsentDrafts()) return "input";
  return null;
}
const WAITING_TEXT: Record<Waiting, string> = {
  window: "Доступна новая версия — страница обновится, когда вы закроете окно",
  input: "Доступна новая версия — страница обновится, когда вы закончите ввод",
  idle: "Доступна новая версия — страница обновится, когда вы прервётесь на 2 минуты",
};

export function UpdateBanner({ pollMs = POLL_MS, idleMs = IDLE_MS }: { pollMs?: number; idleMs?: number }) {
  const [shown, setShown] = useState<SiteVersion | null>(null);
  const [waiting, setWaiting] = useState<Waiting | null>(null);
  const loaded = useRef<string | null>(null);
  const lastActivity = useRef(Date.now());

  useEffect(() => {
    const touch = () => { lastActivity.current = Date.now(); };
    const events = ["keydown", "pointerdown", "input", "wheel"] as const;
    events.forEach((name) => window.addEventListener(name, touch, { passive: true }));
    const stopCounting = countWrites();
    let pending = false;
    let cancelled = false;
    // A chunk failed (ErrorBoundary.watchStaleBuild): reload only for another build on the server. The same build would
    // fail the same way after every reload; offline the reload would put the browser's error page over the ERP.
    const stale = () => { void askServerBuild().then((build) => { if (!cancelled && build === "new") pending = true; }); };
    window.addEventListener(STALE_BUILD_EVENT, stale);

    void fetchVersion().then((current) => {
      if (cancelled || !current) return;
      loaded.current = current.version;
      rememberBuild(current.version);
      if (readSeen() !== current.version && current.news?.length) setShown(current);
      else writeSeen(current.version);
    });

    // Tick often so a pending reload fires soon after the user goes idle; fetch the version only every pollMs.
    const tickMs = Math.min(pollMs, 5_000);
    let lastPoll = Date.now();
    const tick = window.setInterval(() => {
      if (pending) {
        const blocker = reloadBlocker();
        const idle = Date.now() - lastActivity.current >= idleMs;
        if (!blocker && idle) { window.location.reload(); return; }
        setWaiting(blocker ?? "idle");
        return;
      }
      if (Date.now() - lastPoll < pollMs) return;
      lastPoll = Date.now();
      void fetchVersion().then((next) => {
        if (next && loaded.current && next.version !== loaded.current) pending = true;
      });
    }, tickMs);

    return () => {
      cancelled = true;
      window.clearInterval(tick);
      window.removeEventListener(STALE_BUILD_EVENT, stale);
      stopCounting();
      events.forEach((name) => window.removeEventListener(name, touch));
    };
  }, [pollMs, idleMs]);

  const dismiss = () => {
    if (shown) writeSeen(shown.version);
    setShown(null);
  };
  return (
    <>
      {shown && (
        <div className="update-banner" role="status">
          <div className="update-banner-body">
            <strong>Обновлено{shown.date ? `: ${shown.date}` : ""}</strong>
            <ul>{shown.news!.map((line) => <li key={line}>{line}</li>)}</ul>
          </div>
          <button className="link-button" onClick={dismiss} aria-label="Скрыть">Понятно</button>
        </div>
      )}
      {waiting && (
        <div className="update-pending" role="status">
          <span>{WAITING_TEXT[waiting]}</span>
          <button type="button" className="secondary small" onClick={() => window.location.reload()}>Обновить сейчас</button>
        </div>
      )}
    </>
  );
}

// A failed update writes /update-status.json: the ERP keeps running the previous version, and without this the failure
// was silent. The server (deploy/auto-update.sh) gives the reason in one line and `finished_at` (UTC), its log stays
// there; the local auto-update (scripts/auto-update-local.ps1) gives `at` by the clock of its own PC and the tail of the
// log. The next successful update removes the file.
export type UpdateStatus = {
  ok: boolean;
  kind?: "update" | "start" | "fetch";
  finished_at?: string;
  at?: string;
  reason?: string;
  retry?: string | null;
  log?: string[] | string;
};

export const STATUS_URL = "/update-status.json";

async function fetchStatus(): Promise<UpdateStatus | null> {
  try {
    const response = await fetch(STATUS_URL, { cache: "no-store" });
    if (!response.ok) return null;
    const body = (await response.json()) as UpdateStatus;
    return body && body.ok === false ? body : null;
  } catch {
    return null;
  }
}

export function UpdateFailure({ pollMs = POLL_MS }: { pollMs?: number }) {
  const [status, setStatus] = useState<UpdateStatus | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = () => void fetchStatus().then((next) => { if (!cancelled) setStatus(next); });
    load();
    const timer = window.setInterval(load, pollMs);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [pollMs]);

  if (!status) return null;
  const lines = Array.isArray(status.log) ? status.log : status.log ? [status.log] : [];
  const when = parseServerTime(status.finished_at) ? formatServerDateTime(status.finished_at) : status.at;
  const title = status.kind === "fetch" ? "Обновления не скачиваются" : "Обновление не установилось";
  return (
    <div className="error-banner update-failure" role="alert">
      <div>
        <strong>{title}{when ? ` ${when}` : ""}:</strong> {status.reason || "причина не записана"}
        {status.retry && <span className="update-failure-retry"> · {status.retry}</span>}
      </div>
      {lines.length > 0 && <pre className="update-failure-log">{lines.join("\n")}</pre>}
    </div>
  );
}
