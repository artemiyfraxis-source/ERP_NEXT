import { setRightsPrincipal } from "./rights";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import {
  AUTH_REQUIRED_EVENT,
  ApiError,
  CONNECTION_RESTORED_EVENT,
  SESSION_CHECK_EVENT,
  accessLevelLabel,
  failureText,
  identityApi,
  onSessionAnnounced,
  setSessionUser,
  settleParked,
  signedInPerson,
  type Principal,
} from "./api";
import { DraftProvider, DraftStore } from "./formDrafts";
import { setPersonalViewsUser } from "./personalViews";
import { setScanDeviceUser } from "./ScanAgent";
import {
  accessLevelOf,
  canAct,
  canWrite,
  NAVIGATE_REQUEST,
  type NavigateRequest,
  canSee,
  hasAccess,
  hasFullAccess,
  isBlock,
  isViewOnly,
  isSection,
  manualJobsDestination,
  myWork,
  navKey,
  useOpenBlocks,
  procurementMenuTab,
  runsTheSystem,
  sectionOfTab,
  MOVED_TAB_NAMES,
  ALIAS_VIEW,
  ALIAS_PARAMS,
  visibleBlocks,
  visibleNav as visibleNavFor,
  BLOCKS,
  NAV,
  PROCUREMENT_TABS,
  type BlockId,
  type NavItem,
  type Section,
} from "./navigation";
import { LoginPage, SessionChangedDialog, SessionExpiredDialog } from "./LoginPage";
import { UpdateFailure } from "./UpdateBanner";
import { hasUnsaved, isAskingItself, useLeaveAsk } from "./EditSection";
import { SectionErrorBoundary } from "./ErrorBoundary";
import { lazySection, whenIdle } from "./lazySection";
import { OperationEtk } from "./operationEtkPart";
import { HomeToday, myDeeds, sectionCounts, useToday } from "./HomeToday";
import { equipmentSetupApi } from "./equipmentSetupApi";
import { NotificationBell } from "./NotificationBell";
import { ProfilePanel } from "./ProfilePanel";
import { isTsdAddress } from "./devicesApi";
import { TsdEntry, TsdLogin, TsdScreen } from "./TsdPage";
import { ThemeSwitch } from "./ThemeSwitch";
import { CommandPalette, openSearch, SearchEntry } from "./CommandPalette";
import { ViewAsBanner } from "./ViewAs";
import { FOREIGN_LAYER } from "./PageWindow";

// Каждый раздел меню — свой кусок сборки: входной скрипт несёт только оболочку и «Сегодня».
const FulfillmentPage = lazySection(() => import("./FulfillmentPage"), (module) => module.FulfillmentPage, "FulfillmentPage");
const ProcurementPage = lazySection(() => import("./ProcurementPage"), (module) => module.ProcurementPage);
const PurchasingRefsPage = lazySection(() => import("./PurchasingRefsPage"), (module) => module.PurchasingRefsPage);
const PrimaryDocsPage = lazySection(() => import("./PrimaryDocsPage"), (module) => module.PrimaryDocsPage);
const ProductionPage = lazySection(() => import("./ProductionPage"), (module) => module.ProductionPage);
const MachinesPage = lazySection(() => import("./MachinesPage"), (module) => module.MachinesPage);
const EquipmentSetupPage = lazySection(() => import("./EquipmentSetupPage"), (module) => module.EquipmentSetupPage);
const ProductionPlanPage = lazySection(() => import("./ProductionPlanPage"), (module) => module.ProductionPlanPage);
const QualityPage = lazySection(() => import("./QualityPage"), (module) => module.QualityPage);
const ProductionRegistry = lazySection(() => import("./ProductionRegistry"), (module) => module.ProductionRegistry);
const RequestsPage = lazySection(() => import("./RequestsPage"), (module) => module.RequestsPage);
const ReceivingPage = lazySection(() => import("./ReceivingPage"), (module) => module.ReceivingPage);
const WarehousePage = lazySection(() => import("./WarehousePage"), (module) => module.WarehousePage);
const ProductionIntakePage = lazySection(() => import("./ProductionIntakePage"), (module) => module.ProductionIntakePage, "ProductionIntakePage");
const CustomersPage = lazySection(() => import("./CustomersPage"), (module) => module.CustomersPage);
const ReferencesPage = lazySection(() => import("./ReferencesPage"), (module) => module.ReferencesPage);
const NotificationsPage = lazySection(() => import("./NotificationsPage"), (module) => module.NotificationsPage);
const OperationsPage = lazySection(() => import("./OperationsPage"), (module) => module.OperationsPage);
const TechcardsPage = lazySection(() => import("./TechcardsPage"), (module) => module.TechcardsPage);
const ProjectsPage = lazySection(() => import("./ProjectsPage"), (module) => module.ProjectsPage);
// Экран чертежа жгута и «Библиотека компонентов» (открывается из него) — тоже отдельными кусками.
const HarnessPage = lazySection(() => import("./HarnessPage"), (module) => module.HarnessPage);
const ComponentLibraryPage = lazySection(() => import("./ComponentLibraryPage"), (module) => module.ComponentLibraryPage);
const StaffPage = lazySection(() => import("./StaffPage"), (module) => module.StaffPage);
const EmployeeCardPage = lazySection(() => import("./EmployeeCardPage"), (module) => module.EmployeeCardPage);
const AccessPage = lazySection(() => import("./AccessPage"), (module) => module.AccessPage);
/** Качается заранее, в простое, тем, у кого пункт в меню (`ahead`: оборванная связь ничего не портит, downloadChunk.ts):
 *  сначала разделы, где ждут скан (открытый слышит сканер сразу), и только за ними — окно «ЭТК» из «Заданий» (первый
 *  щелчок после релиза на планшете у стола не ждёт), чтобы не отнимать у них канал. */
type Ahead = Partial<Record<Section, { ahead: () => Promise<unknown> }>>;
const AHEAD_SCAN: Ahead = { kitting: FulfillmentPage, intake: ProductionIntakePage };
const AHEAD_THEN: Ahead = { myops: OperationEtk };

/** `user`: with `section=card` — whose card (empty — own); with `section=staff` — whose edit form opens at once.
 *  `tsd`: the ТСД screen (`?section=tsd`) — full screen, its own PIN sign-in. */
type Place = { section: Section; block: BlockId | null; user?: string | null; tab?: string | null; harness?: { project: string; index: string; library?: boolean }; tsd?: boolean; unknown?: string };

function placeFromUrl(): Place {
  const params = new URLSearchParams(window.location.search);
  let value = params.get("section");
  if (isTsdAddress()) return { section: "cabinet", block: null, tsd: true };
  // A tab that moved to another section (MOVED_TABS): the address bar says the new place, the tab and its filters stay.
  const moved = value && sectionOfTab(value, params.get("tab"));
  if (moved && moved !== value) {
    const url = new URL(window.location.href);
    url.searchParams.set("section", moved);
    const renamed = value ? MOVED_TAB_NAMES[value]?.[params.get("tab") ?? ""] : undefined;
    if (renamed) url.searchParams.set("tab", renamed);
    if (value === "labeldesigner") url.searchParams.set("printer", "labels");
    const view = value ? ALIAS_VIEW[value] : undefined;
    if (view) url.searchParams.set("view", view);
    for (const [name, text] of Object.entries(value ? ALIAS_PARAMS[value] ?? {} : {})) { if (!url.searchParams.has(name)) url.searchParams.set(name, text); }
    window.history.replaceState(window.history.state, "", url);
    value = moved;
  }
  if (value === "warehouse") return { section: "stock", block: null };
  if (value === "projects" && params.get("project") && params.get("harness")) {
    return { section: value, block: null, harness: { project: params.get("project")!, index: params.get("harness")!, library: params.get("library") === "1" } };
  }
  if (isSection(value)) return { section: value, block: null, user: params.get("user") || null, tab: value === "procurement" ? params.get("tab") : null };
  const block = params.get("block");
  // A section or block the ERP does not have (a mistyped or outdated link): home, with a line saying so.
  const unknown = value || (block && !isBlock(block) ? block : null);
  return { section: "cabinet", block: isBlock(block) ? block : null, ...(unknown ? { unknown } : {}) };
}

function bindPersonalState(userId: string | null) {
  setPersonalViewsUser(userId);
  setScanDeviceUser(userId);
}

export function App() {
  const [principal, setPrincipal] = useState<Principal | null>(null);
  const viewerId = principal?.viewing?.viewer.id ?? principal?.user.id;
  // «Моя работа» first, the other blocks folded by default (RD5a); the blocks a person opened are kept as a list.
  const openBlocks = useOpenBlocks(viewerId ? `erp-sidebar-open:${viewerId}` : null);
  function acceptPrincipal(next: Principal | null) {
    bindPersonalState(next?.user.id ?? null);
    // Every request names the person on screen; the server refuses it once the session is someone else's (SHELL-04).
    setSessionUser(next ? signedInPerson(next) : null);
    setPrincipal(next);
  }
  const [loading, setLoading] = useState(true);
  const [place, setPlace] = useState<Place>(placeFromUrl);
  // The address bar changed under us (global search, back button): pages that read their start filter from it remount.
  const [visit, setVisit] = useState(0);
  const [shellError, setShellError] = useState("");
  // On a tablet the sidebar is a drawer behind «☰»; any navigation closes it.
  const [navOpen, setNavOpen] = useState(false);
  // A link to a section closed to this person or unknown to the ERP (SHELL-20): the line above the home screen.
  const [denied, setDenied] = useState("");
  const compactShell = useMediaQuery(COMPACT_SHELL);
  // The first «who am I» failed without a 401 (no network, deadline): the error and «Повторить», not the login form.
  const [bootError, setBootError] = useState("");
  // A background 401 (bell poll, any page) while signed in: the page stays mounted under the sign-in dialog.
  const [expired, setExpired] = useState(false);
  // Another tab signed someone else in (SHELL-04): who it is now; the shell stays inert under the dialog like `expired`.
  const [changedTo, setChangedTo] = useState<Principal | null>(null);
  const principalRef = useRef<Principal | null>(null);
  principalRef.current = principal;
  const expiredRef = useRef(false);
  expiredRef.current = expired;
  useEffect(() => { setRightsPrincipal(principal); }, [principal]);
  // Unsent forms per user (F07); lives as long as the tab, never in browser storage.
  const drafts = useRef(new DraftStore(true)).current;

  function loadPrincipal() {
    bindPersonalState(null);
    setLoading(true);
    setBootError("");
    identityApi
      .me()
      .then(acceptPrincipal)
      .catch((error) => {
        if (error instanceof ApiError && error.status === 401) return;
        setBootError(failureText(error, "ERP не ответила"));
      })
      .finally(() => setLoading(false));
  }

  useEffect(loadPrincipal, []);

  useEffect(() => {
    if (!principal || place.section !== "manualjobs") return;
    const destination = manualJobsDestination(principal);
    if (!destination) return;
    const url = new URL(window.location.href);
    url.searchParams.set("section", destination);
    url.searchParams.set("view", destination === "machines" ? "journal" : "work-materials");
    url.searchParams.delete("block");
    url.searchParams.delete("tab");
    window.history.replaceState(window.history.state, "", url);
    setPlace(placeFromUrl());
    setVisit(count => count + 1);
  }, [principal, place.section]);


  useEffect(() => {
    const requireLogin = () => {
      if (principalRef.current) { bindPersonalState(null); setExpired(true); }
    };
    window.addEventListener(AUTH_REQUIRED_EVENT, requireLogin);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, requireLogin);
  }, []);

  // Two tabs share one sign-in (SHELL-04). Another tab's sign-in or sign-out, a request the server refused because the
  // session is someone else's, or coming back to this tab asks who is signed in now: someone else → the dialog (never
  // the old name and menu with silent refusals); the same person signed in again elsewhere → the expiry dialog closes.
  const checking = useRef({ busy: false, at: 0, again: false });
  useEffect(() => {
    const check = (throttled: boolean) => {
      const shown = principalRef.current;
      if (!shown) return;
      // A reason to check while a check runs (a refused request) is not dropped: one more check follows.
      if (checking.current.busy) { if (!throttled) checking.current.again = true; return; }
      if (throttled && Date.now() - checking.current.at < 3000) return;
      checking.current = { busy: true, at: Date.now(), again: false };
      identityApi.me()
        .then((fresh) => {
          const current = principalRef.current;
          if (!current) return;
          if (signedInPerson(fresh) !== signedInPerson(current)) {
            bindPersonalState(null);
            setChangedTo(fresh);
            setExpired(true);
          } else if (expiredRef.current) signInAgain(fresh);
          else {
            if (JSON.stringify(fresh) !== JSON.stringify(current)) acceptPrincipal(fresh);
            // The same person again (B signed in and A back within seconds): reads refused meanwhile go on.
            settleParked(true);
          }
        })
        .catch(() => undefined) // 401 opens the expiry dialog by itself (AUTH_REQUIRED_EVENT); no network — next time
        .finally(() => {
          checking.current.busy = false;
          if (checking.current.again) { checking.current.again = false; check(false); }
        });
    };
    const now = () => check(false);
    const back = () => { if (document.visibilityState === "visible") check(true); };
    const unsubscribe = onSessionAnnounced(now);
    window.addEventListener(SESSION_CHECK_EVENT, now);
    window.addEventListener("focus", back);
    document.addEventListener("visibilitychange", back);
    return () => {
      unsubscribe();
      window.removeEventListener(SESSION_CHECK_EVENT, now);
      window.removeEventListener("focus", back);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);

  const [setupAccess, setSetupAccess] = useState<{ principal: Principal; state: "ready" | "disabled" | "denied" | "error"; error?: string } | null>(null);
  const [setupRetry, setSetupRetry] = useState(0);
  useEffect(() => {
    if (!principal || place.tsd) return;
    let alive = true;
    // «Наладка оборудования» закрыта в «Доступах» (`eqsetup`) — сервер ответит 403, не спрашиваем.
    if (!canSee(principal, "eqsetup")) { setSetupAccess({ principal, state: "denied" }); return; }
    setSetupAccess(null);
    equipmentSetupApi.viewer().then(() => { if (alive) setSetupAccess({ principal, state: "ready" }); }).catch(reason => {
      if (!alive) return;
      const state = reason instanceof ApiError && reason.status === 404 ? "disabled"
        : reason instanceof ApiError && reason.status === 403 ? "denied" : "error";
      setSetupAccess({ principal, state, error: failureText(reason, "Не удалось проверить доступ к наладке") });
    });
    return () => { alive = false; };
  }, [principal, setupRetry, place.tsd]);
  const setupState = setupAccess?.principal === principal ? setupAccess : null;
  const setupAvailable = setupState?.state === "ready";
  const visibleNav = useMemo(() => (principal ? visibleNavFor(principal, { equipmentSetup: setupAvailable }) : []), [principal, setupAvailable]);
  const blocks = useMemo(() => (principal ? visibleBlocks(principal, { equipmentSetup: setupAvailable }) : []), [principal, setupAvailable]);
  const homeCapabilities = useMemo(() => ({ equipmentSetup: setupAvailable }), [setupAvailable]);
  const myWorkItems = useMemo(() => (principal ? myWork(principal, homeCapabilities) : []), [principal, homeCapabilities]);
  useEffect(() => {
    // ТСД — свой экран: разделы ему не нужны, а Chrome 70 разбирал бы их впустую.
    if (place.tsd) return;
    const scan = visibleNav.flatMap(({ id }) => AHEAD_SCAN[id] ?? []);
    const then = visibleNav.flatMap(({ id }) => AHEAD_THEN[id] ?? []);
    if (!scan.length && !then.length) return;
    let live = true;
    // Не скачалось — раздел или окно само попробует ещё раз и скажет об ошибке, когда его откроют.
    const fetchAhead = (parts: typeof scan) => Promise.allSettled(parts.map((part) => part.ahead()));
    const cancel = whenIdle(() => { void fetchAhead(scan).then(() => { if (live) void fetchAhead(then); }); });
    return () => { live = false; cancel(); };
  }, [visibleNav, place.tsd]);
  // «Мои дела» for the home screen and the numbers of «Моя работа». The quick part (`/api/today`) is read on every return
  // to the home screen and every two minutes while the tab is in sight (a hidden tab polls nothing and catches up when it
  // comes back); the project rows (`/api/today/projects`, the whole «Проекты» facts) only while the home screen is open.
  const onHome = place.section === "cabinet" && !place.block;
  const [quickTick, setQuickTick] = useState(0);
  // The mount read already covers a first view of the home screen: no second request for it.
  const homeSeen = useRef<number | null>(onHome ? visit : null);
  useEffect(() => {
    if (!onHome || homeSeen.current === visit) return;
    homeSeen.current = visit;
    setQuickTick((tick) => tick + 1);
  }, [onHome, visit]);
  useEffect(() => {
    let missed = false;
    const timer = window.setInterval(() => {
      if (document.hidden) { missed = true; return; }
      setQuickTick((tick) => tick + 1);
    }, TODAY_REFRESH_MS);
    const back = () => { if (!document.hidden && missed) { missed = false; setQuickTick((tick) => tick + 1); } };
    document.addEventListener("visibilitychange", back);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", back); };
  }, []);
  const today = useToday(place.tsd ? null : principal, quickTick, onHome && !place.tsd ? visit : null);
  const workCounts = useMemo(() => principal && today.state === "ready" ? sectionCounts(myDeeds(today.data.rows, principal, myWorkItems)) : {},
    [today, principal, myWorkItems]);

  // A section or block this person cannot open, or one the ERP does not have: home with a line saying which and why,
  // and the address bar corrected to home — not a silent home screen under the old address (SHELL-20).
  useEffect(() => {
    if (!principal || place.tsd) return;
    const section = NAV.find(({ id }) => id === place.section);
    const text = place.unknown ? `Такого раздела в ERP нет («${place.unknown}») — открыта главная.`
      : section && !["cabinet", "manualjobs", "equipmentsetup"].includes(place.section) && !visibleNav.some(({ id }) => id === place.section)
        ? `Нет доступа к разделу «${section.label}» — обратитесь к администратору.`
        : place.section === "cabinet" && place.block && !blocks.some(({ id }) => id === place.block)
          ? `Нет доступа к блоку «${BLOCKS.find(({ id }) => id === place.block)?.title ?? place.block}» — обратитесь к администратору.`
          : "";
    if (!text) return;
    setDenied(text);
    const url = new URL(window.location.href);
    url.search = "";
    window.history.replaceState(window.history.state, "", url);
    setPlace({ section: "cabinet", block: null });
  }, [principal, place, visibleNav, blocks]);

  // The browser tab names the screen (SHELL-15): «Склад — Fraxis ERP», so several open tabs and the history differ.
  useEffect(() => {
    document.title = `${placeTitle(place, principal, blocks)} — Fraxis ERP`;
  }, [place, principal, blocks]);

  // Esc closes the drawer — unless a window or a popup is open over the page: that layer owns its Esc (PageWindow rule).
  useEffect(() => {
    if (!navOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing) return;
      if (document.querySelector(ESC_LAYERS)) return;
      setNavOpen(false);
      document.querySelector<HTMLElement>(".nav-toggle")?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navOpen]);

  function go(next: Place) {
    // The address carries only the new place (SHELL-16): every parameter of the screen we leave (`rfq`, `filter`, `upd`,
    // `printer`…) stays behind, so a bookmark or a copied link opens exactly this screen.
    const url = new URL(window.location.href);
    url.search = "";
    if (next.section !== "cabinet") url.searchParams.set("section", next.section);
    else if (next.block) url.searchParams.set("block", next.block);
    if (next.user) url.searchParams.set("user", next.user);
    if (next.tab) url.searchParams.set("tab", next.tab);
    // The same address again (a second click on the open item) is no new step for «Назад».
    if (url.href === window.location.href) window.history.replaceState({}, "", url);
    else window.history.pushState({}, "", url);
    // Through the shell's own popstate listener: the place, a fresh visit (a page keyed by it starts on its first tab)
    // and the closed drawer; pages that keep a tab in the address (`useUrlChoice`) re-read it too.
    window.dispatchEvent(new PopStateEvent("popstate"));
  }
  // A person's click on the menu, a tile or «Моя карточка» asks first when the open screen holds unsaved edits (the access
  // matrix, an «EditSection» block); `go` itself is for programmatic moves (session switch, redirects) and never asks.
  const [leave, leaveWindow] = useLeaveAsk();
  const goAsk = (next: Place) => leave(() => go(next));
  // Every other way out (Ctrl+K, the bell, the home deeds, a link in a notification, the browser's «Назад») meets the same
  // question: `openPlace` asks through `erp:navigate-request`. A real «Назад» has already moved the browser: «Уйти без
  // сохранения» just takes the new place, «Вернуться к правкам» steps forward again (`history.go`) — the exact address
  // the person was on, tab parameters included, and no extra history entry. A window that asks its own «Закрыть без…?»
  // keeps the only question; a second «Назад» while the question is open is counted and undone with the first.
  const shown = useRef(withoutHash(window.location.href));
  const backSteps = useRef(0);
  const restoring = useRef(false);
  useEffect(() => {
    const accept = () => {
      shown.current = withoutHash(window.location.href);
      setPlace(placeFromUrl()); setVisit((count) => count + 1); setNavOpen(false); setDenied("");
    };
    const listener = (event: Event) => {
      // Only a person's Back/Forward is trusted: the shell's own moves (`go`, `openPlace`) dispatch a synthetic popstate.
      if (event.isTrusted) {
        if (restoring.current) { restoring.current = false; return; }
        if (backSteps.current) { backSteps.current += 1; return; }
        // Back/Forward over a pure #hash change: same screen, no new visit (a screen keyed by it would lose its edits).
        if (withoutHash(window.location.href) === shown.current) return;
        if (withoutHash(window.location.href) !== shown.current && (hasUnsaved() || isAskingItself())) {
          backSteps.current = 1;
          const stay = () => {
            const steps = backSteps.current;
            backSteps.current = 0;
            restoring.current = true;
            // `go` fires one popstate (clears the flag); if it fires none (no forward entry), the timer frees the next real Back.
            window.setTimeout(() => { restoring.current = false; }, 250);
            window.history.go(steps);
          };
          if (isAskingItself()) stay();
          else leave(() => { backSteps.current = 0; accept(); }, undefined, stay);
          return;
        }
      }
      accept();
    };
    const request = (event: Event) => {
      const detail = (event as CustomEvent<NavigateRequest>).detail;
      detail.handled = true;
      if (!isAskingItself()) leave(detail.proceed);
    };
    // The screens move the address themselves (`replaceState` for a tab or a filter): `shown` follows every such move, so
    // only a person's Back/Forward to another address is ever compared against it.
    const { pushState, replaceState } = window.history;
    const follow = <T extends typeof pushState>(original: T) => function (this: History, ...args: Parameters<T>) {
      const result = original.apply(this, args);
      shown.current = withoutHash(window.location.href);
      return result;
    } as T;
    window.history.pushState = follow(pushState);
    window.history.replaceState = follow(replaceState);
    window.addEventListener("popstate", listener);
    window.addEventListener(NAVIGATE_REQUEST, request);
    return () => {
      window.history.pushState = pushState; window.history.replaceState = replaceState;
      window.removeEventListener("popstate", listener); window.removeEventListener(NAVIGATE_REQUEST, request);
    };
  }, [leave]);
  const navigate = (section: Section) => goAsk({ section, block: null });
  const openItem = (item: NavItem) => goAsk({ section: item.id, block: null, tab: item.tab ?? null });
  // «Карточка проекта» from the production plan (SUPPLYMAP planAct_ 'card' → openKitsetCard): the kitset card
  // in «Проекты».
  function openProjectCard(project: string) {
    leave(() => {
      go({ section: "projects", block: null });
      const url = new URL(window.location.href);
      url.searchParams.set("project", project);
      window.history.replaceState({}, "", url);
    });
  }
  // «Личная карточка»: own (no id) or someone else's (staffdir view); the edit form of «Сотрудники» opens on the card's «Редактировать».
  const openCard = (user?: string) => goAsk({ section: "card", block: null, user: user ?? null });
  const openStaffEdit = (user: string) => goAsk({ section: "staff", block: null, user });

  // «Режим админа» (SUPPLYMAP toggleAdmin → portalToggleAdmin): the role and sections change, so back to the home screen.
  const [switching, setSwitching] = useState(false);
  const toggleAdmin = () => leave(() => void switchAdminMode());
  async function switchAdminMode() {
    if (!principal || switching) return;
    setShellError("");
    setSwitching(true);
    try {
      const next = await identityApi.adminMode(!principal.admin_mode);
      acceptPrincipal(next);
      go({ section: "cabinet", block: null });
    } catch (error) {
      setShellError(error instanceof Error ? error.message : "Режим админа не переключён");
    } finally {
      setSwitching(false);
    }
  }

  // «Смотреть как сотрудник» (из своей карточки): весь ERP глазами выбранного — с главного экрана, как у него.
  function startViewAs(employee: { id: string }): Promise<void> {
    if (!hasUnsaved()) return switchToViewAs(employee);
    leave(() => { void switchToViewAs(employee).catch((error) => setShellError(error instanceof Error ? error.message : "Просмотр не включён")); });
    return Promise.resolve();
  }
  async function switchToViewAs(employee: { id: string }) {
    bindPersonalState(null);
    try {
      const viewed = await identityApi.viewAs(employee.id);
      acceptPrincipal(viewed);
      go({ section: "cabinet", block: null });
    } catch (error) {
      bindPersonalState(principal?.user.id ?? null);
      throw error;
    }
  }
  // «Вернуться к себе» — туда, откуда начали: своя карточка.
  function exitViewAs(): Promise<void> {
    if (!hasUnsaved()) return leaveViewAs();
    leave(() => { void leaveViewAs().catch((error) => setShellError(error instanceof Error ? error.message : "Просмотр не закрыт")); });
    return Promise.resolve();
  }
  async function leaveViewAs() {
    bindPersonalState(null);
    try {
      const own = await identityApi.stopViewAs();
      acceptPrincipal(own);
      go({ section: "card", block: null });
    } catch (error) {
      bindPersonalState(principal?.user.id ?? null);
      throw error;
    }
  }

  // «Выход не выполнен» for want of a connection goes away by itself once the server answers again (SHELL-05).
  const signOutOffline = useRef(false);
  useEffect(() => {
    const restored = () => { if (signOutOffline.current) { signOutOffline.current = false; setShellError(""); } };
    window.addEventListener(CONNECTION_RESTORED_EVENT, restored);
    return () => window.removeEventListener(CONNECTION_RESTORED_EVENT, restored);
  }, []);

  async function signOut() {
    setShellError("");
    signOutOffline.current = false;
    const leaving = principal;
    bindPersonalState(null);
    const signedOut = () => {
      if (leaving) drafts.clearUser(leaving.user.id);
      setExpired(false);
      setChangedTo(null);
      acceptPrincipal(null);
    };
    try {
      await identityApi.logout();
      signedOut();
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        signedOut();
        return;
      }
      signOutOffline.current = error instanceof TypeError;
      setShellError(
        error instanceof TypeError
          ? "Выход не выполнен: нет связи с ERP. Нажмите «Выйти» ещё раз, когда связь вернётся."
          : error instanceof Error
          ? `Выход не выполнен: ${error.message}`
          : "Выход не выполнен: сервер недоступен",
      );
      bindPersonalState(leaving?.user.id ?? null);
    }
  }

  // Signed in again over the kept page (the expiry dialog, or «Продолжить как …» after another tab's sign-in). The same
  // user goes on where they were: the reads that waited for the sign-in go again, so the screen shows its data (SHELL-03).
  // Someone else gets a fresh shell (the `key` below), and the first user's unsent forms stay keyed to them, out of the
  // newcomer's sight.
  function signInAgain(next: Principal) {
    const before = principalRef.current;
    const same = before !== null && before.user.id === next.user.id && signedInPerson(before) === signedInPerson(next);
    setExpired(false);
    setChangedTo(null);
    acceptPrincipal(next);
    settleParked(same);
  }

  if (loading) return <div className="screen-center muted">Загружаем ERP…</div>;
  if (!principal && bootError) {
    return <div className="screen-center boot-error">
      <div className="error-banner" role="alert">{bootError}</div>
      <button className="primary" onClick={loadPrincipal}>Повторить</button>
    </div>;
  }
  if (!principal) return place.tsd ? <TsdEntry onLogin={acceptPrincipal} /> : <LoginPage onLogin={acceptPrincipal} />;
  // ТСД склада: its own full-screen frame and PIN sign-in; without the
  // warehouse section the screen hands over to the ordinary shell.
  if (place.tsd) {
    return <>
      <TsdScreen key={principal.user.id} principal={principal} onSignOut={() => leave(() => void signOut())}
        onLeave={() => goAsk({ section: "cabinet", block: null })} />
      {leaveWindow}
      {expired && <div className="tsd-relogin"><TsdLogin onLogin={signInAgain}
        title={changedTo ? `Вошёл другой сотрудник (${changedTo.user.name}) — войдите снова` : "Сессия истекла — войдите снова"} /></div>}
    </>;
  }
  const relogin = changedTo
    ? <SessionChangedDialog shown={principal} current={changedTo} onContinue={() => signInAgain(changedTo)} onLogin={signInAgain} />
    : expired && <SessionExpiredDialog onLogin={signInAgain} />;
  // A section or block the principal cannot open falls back to the home screen.
  // «Наладка оборудования» — вкладка «Запросы на наладку» «Оборудования» (владелец 19.11.2026): её старая ссылка
  // открывает «Оборудование» на этой вкладке (там же окно задания со всеми шагами наладки).
  const seesMachines = visibleNav.some(({ id }) => id === "machines");
  const seesNotifications = visibleNav.some(({ id }) => id === "notifications");
  const activeSection = place.section === "manualjobs" ? "manualjobs"
    : place.section === "equipmentsetup" && seesMachines ? "machines"
    : place.section === "equipmentsetup" || visibleNav.some(({ id }) => id === place.section) ? place.section : "cabinet";
  const activeWithin = visibleNav.find(({ id }) => id === activeSection)?.within;
  const activeBlock = activeSection === "cabinet" ? blocks.find((block) => block.id === place.block) ?? null : null;
  // «Снабжение» is menu items per tab: the lit one follows `?tab=`; the «Заявки» register lights the «Заявки» tab.
  const procurementTab = procurementMenuTab(place.tab, !canAct(principal, "procurement"));
  const isActive = (item: NavItem) => item.tab
    ? (activeSection === "procurement" && item.tab === procurementTab) || (activeWithin === "procurement" && item.tab === "requests")
    : activeSection === item.id || activeWithin === item.id;
  // A screen of «Моя работа» lights its item there and unfolds no block; a tab item of another section («База данных →
  // Средства измерений») only on its own tab.
  // «Техкарты проектов» open inside «Проекты»: when the screen itself is in «Моя работа», its parent stays unlit.
  const exactWork = myWorkItems.some((item) => !item.tab && item.id === activeSection);
  const workActive = (item: NavItem) => item.tab && item.id !== "procurement"
    ? activeSection === item.id && new URLSearchParams(window.location.search).get("tab") === item.tab
    : exactWork && !item.tab ? item.id === activeSection : isActive(item);
  const inWork = !activeBlock && myWorkItems.some((item) => workActive(item));
  const currentBlock = activeBlock?.id ?? (inWork ? undefined : visibleNav.find(({ id }) => id === activeSection)?.block);
  const workKeys = new Set(myWorkItems.map(navKey));
  const foldByDefault = myWorkItems.length > 0;
  // The level's name under the user (the backend adds «· режим» while the admin mode is on).
  // Чертёж жгута — на весь экран, без меню: редактору нужна вся площадь.
  if (place.harness && visibleNav.some(({ id }) => id === "projects")) {
    // Under the drafts provider too: a missing chunk must not reload away an unsent form of another section.
    // Keyed, so that the shell and the editor never share a mounted node.
    return <DraftProvider key="harness" store={drafts} userId={principal.user.id}>
      <div key={principal.user.id} className="harness-host" inert={expired}>
        <ViewAsBanner principal={principal} onExit={exitViewAs} />
        <SectionErrorBoundary>
        {/* Keyed: the screen left behind is unmounted at once, not hidden with its key listeners still on. */}
        <Suspense key={place.harness.library ? "library" : "harness"} fallback={<div className="screen-center muted">Загрузка редактора…</div>}>
          {place.harness.library
            ? <ComponentLibraryPage project={place.harness.project} index={place.harness.index} canEdit={principal.permissions.projects === "edit"} />
            : <HarnessPage project={place.harness.project} index={place.harness.index} canEdit={principal.permissions.projects === "edit"} />}
        </Suspense>
        </SectionErrorBoundary>
      </div>
      {relogin}
    </DraftProvider>;
  }
  const levelName = principal.role_label || (accessLevelOf(principal) ? accessLevelLabel(accessLevelOf(principal)) : "");

  return (
    <DraftProvider store={drafts} userId={principal.user.id}>
    <div key={principal.user.id} className={navOpen ? "app-shell shell nav-open" : "app-shell shell"} inert={expired}>
      {leaveWindow}
      <div className="topbar">
        <button className="nav-toggle" aria-label="Меню" aria-expanded={navOpen} onClick={() => setNavOpen((open) => !open)}>☰</button>
        <strong className="wordmark">FRAXIS</strong>
        <span className="mod">ERP</span>
        <button className="topbar-search" aria-label="Поиск по ERP" onClick={openSearch}>Поиск</button>
        {/* Tablet: the bell stays in sight, not inside the closed drawer (SHELL-12); one bell at a time — one poll. */}
        {compactShell && seesNotifications && <NotificationBell open={() => navigate("notifications")} />}
      </div>
      {navOpen && <div className="nav-scrim" aria-hidden="true" onClick={() => setNavOpen(false)} />}
      <aside className="sidebar side">
        <div className="brand">
          <strong className="wordmark">FRAXIS</strong>
          <span className="mod">ERP</span>
          {!compactShell && seesNotifications && <NotificationBell open={() => navigate("notifications")} />}
        </div>
        <SearchEntry />
        <nav aria-label="Основная навигация">
          {visibleNav.filter((item) => !item.block).map((item) => <NavButton key={navKey(item)} item={item} active={activeSection === item.id && !activeBlock} open={openItem} />)}
          {foldByDefault && <div className="nav-group nav-my-work">
            <h4 id="nav-my-work">Моя работа</h4>
            <div role="group" aria-labelledby="nav-my-work">
              {myWorkItems.map((item) => <NavButton key={navKey(item)} item={item} active={workActive(item)} open={openItem} count={workCounts[item.id]} />)}
            </div>
          </div>}
          {blocks.map((block) => {
            // A screen already in «Моя работа» is not repeated in its block; a block left empty goes.
            const items = block.items.filter((item) => !workKeys.has(navKey(item)));
            if (!items.length) return null;
            const expanded = currentBlock === block.id || (openBlocks.open ? openBlocks.open.has(block.id) : !foldByDefault);
            return <div className="nav-group" key={block.id}>
              <h4><button type="button" className="nav-group-toggle" aria-expanded={expanded} aria-disabled={currentBlock === block.id}
                aria-controls={`nav-block-${block.id}`} onClick={() => { if (currentBlock !== block.id) openBlocks.toggle(block.id, foldByDefault ? [] : blocks.map(({ id }) => id)); }}>
                <span className="caret" aria-hidden="true">{expanded ? "▾" : "▸"}</span>{block.title}
                {!expanded && <span className="nav-group-count" aria-hidden="true"> · {items.length}</span>}
              </button></h4>
              <div id={`nav-block-${block.id}`} hidden={!expanded}>
                {items.map((item) => <NavButton key={navKey(item)} item={item} active={!inWork && isActive(item)} open={openItem} />)}
              </div>
            </div>;
          })}
        </nav>
        <div className="profile side-foot">
          <strong>{principal.user.name}</strong>
          {levelName && <span className="role-label">{levelName}</span>}
          <span>{principal.user.department}</span>
          {principal.can_admin_mode && (
            <button
              className={principal.admin_mode ? "secondary small admin-mode on" : "secondary small admin-mode"}
              disabled={switching}
              onClick={() => void toggleAdmin()}
            >
              {switching ? "…" : principal.admin_mode ? "Выйти из админа" : "Режим админа"}
            </button>
          )}
          <ProfilePanel openCard={() => openCard()} />
          <ThemeSwitch />
          <button
            className="link-button"
            onClick={() => leave(() => void signOut())}
          >
            Выйти
          </button>
        </div>
      </aside>
      <CommandPalette principal={principal} capabilities={{ equipmentSetup: setupAvailable }} />
      <main className="workspace main">
        <ViewAsBanner principal={principal} onExit={exitViewAs} />
        {shellError && <div className="shell-error error-banner" role="alert">{shellError}</div>}
        {runsTheSystem(principal) && <UpdateFailure />}
        <SectionErrorBoundary resetKey={`${activeSection}:${activeBlock?.id ?? ""}:${visit}`}>
        {/* Keyed by the section: React would otherwise keep the previous one mounted but hidden while the next chunk
            loads, and its scan listener would act on a scan nobody sees. */}
        <Suspense key={activeSection} fallback={<p className="empty">Загрузка…</p>}>
        {activeSection === "cabinet" && !activeBlock && denied && <div className="warning-inline shell-denied" role="alert">{denied}</div>}
        {/* Главная «Сегодня» (RD5a): дела сотрудника по его правам вместо плиток блоков; `?block=` открывает блок, как раньше. */}
        {activeSection === "cabinet" && !activeBlock && <HomeToday principal={principal} workItems={myWorkItems} capabilities={homeCapabilities} showNotifications={seesNotifications} today={today} />}
        {activeBlock && <BlockPage principal={principal} block={activeBlock} open={openItem} home={() => goAsk({ section: "cabinet", block: null })} />}
        {activeSection === "projects" && <ProjectsPage key={visit} principal={principal} />}
        {activeSection === "techcards" && <TechcardsPage key={visit} principal={principal} view="projects" />}
        {activeSection === "tctemplates" && <ReferencesPage principal={principal} initialTab="templates" />}
        {activeSection === "newrequest" && <RequestsPage principal={principal} view="create" />}
        {activeSection === "myrequests" && <RequestsPage principal={principal} view="mine" />}
        {activeSection === "requests" && <RequestsPage principal={principal} />}
        {activeSection === "procurement" && <ProcurementPage key={visit} readOnly={!canWrite(principal, "procurement")} buyerName={principal.user.name}
          canHandoff={canWrite(principal, "procurement") || canWrite(principal, "requests")} openRegister={visibleNav.some(({ id }) => id === "requests") ? () => navigate("requests") : undefined} />}
        {activeSection === "purchasingrefs" && <PurchasingRefsPage key={visit} readOnly={!canWrite(principal, "procurement")} />}
        {activeSection === "primarydocs" && <PrimaryDocsPage key={visit} readOnly={!canWrite(principal, "procurement")} />}
        {activeSection === "receiving" && <ReceivingPage readOnly={!canWrite(principal, "receiving")} />}
        {activeSection === "stock" && <WarehousePage key={visit} admin={hasFullAccess(principal)} readOnly={!canWrite(principal, "warehouse")}
          canEditReferences={hasAccess(principal.permissions, "erpref", "edit")} finishedGoods={canSee(principal, "shipping") || canSee(principal, "shipping_goods")}
          equipment={canSee(principal, "warehouse")} canFinish={canWrite(principal, "warehouse") && canWrite(principal, "shipping_goods")} />}
        {activeSection === "intake" && <ProductionIntakePage key={visit} principal={principal} />}
        {activeSection === "customers" && <CustomersPage key={visit} principal={principal} />}
        {activeSection === "kitting" && <FulfillmentPage principal={principal} mode="all" />}
        {activeSection === "prodplan" && <ProductionPlanPage principal={principal} openProjectCard={visibleNav.some(({ id }) => id === "projects") ? openProjectCard : undefined} />}
        {activeSection === "production" && <ProductionPage key={visit} principal={principal} />}
        {activeSection === "equipmentsetup" && (setupAvailable
          ? <Suspense fallback={<p className="empty">Загрузка наладки…</p>}><EquipmentSetupPage principal={principal} /></Suspense>
          : <section className="page"><h1>Наладка оборудования</h1>
            {!setupState ? <p className="empty" role="status">Проверяем доступ к наладке…</p>
              : <><p className={setupState.state === "error" ? "error-banner" : "empty"} role={setupState.state === "error" ? "alert" : "status"}>
                {setupState.state === "disabled" ? "Наладка оборудования ещё не включена." : setupState.state === "denied" ? "Наладка недоступна этому сотруднику." : setupState.error}
              </p><button className="secondary" onClick={() => setSetupRetry(value => value + 1)}>Проверить снова</button></>}
          </section>)}
        {activeSection === "machines" && <MachinesPage key={visit} setupViewer={setupAvailable}
          initialView={place.section === "equipmentsetup" ? "setup" : undefined}
          canWrite={canWrite(principal, "production") || canWrite(principal, "myops")} canQuality={canWrite(principal, "quality")} />}
        {activeSection === "manualjobs" && <section className="page"><h1>Журнал работ</h1>
          {manualJobsDestination(principal) ? <p className="empty">Загрузка…</p>
            : <p className="error-banner" role="alert">Журнал работ вам не открыт.</p>}
        </section>}
        {activeSection === "myops" && <ProductionPage principal={principal} mine />}
        {activeSection === "quality" && <QualityPage principal={principal} />}
        {activeSection === "registry" && <ProductionRegistry />}
        {activeSection === "references" && <ReferencesPage key={visit} principal={principal} />}
        {activeSection === "notifications" && <NotificationsPage />}
        {activeSection === "operations" && <OperationsPage />}
        {activeSection === "staff" && <StaffPage key={visit} openCard={openCard} openUserId={place.user} />}
        {activeSection === "card" && <EmployeeCardPage
          key={place.user ?? "own"}
          principal={principal}
          userId={place.user}
          openProject={visibleNav.some(({ id }) => id === "projects") ? openProjectCard : undefined}
          openMyRequests={visibleNav.some(({ id }) => id === "myrequests") ? () => navigate("myrequests") : undefined}
          openStaffEdit={openStaffEdit}
          openCard={openCard}
          openStaff={() => navigate("staff")}
          startViewAs={startViewAs}
        />}
        {activeSection === "access" && <AccessPage viewerId={viewerId ?? principal.user.id} />}
        </Suspense>
        </SectionErrorBoundary>
      </main>
    </div>
    {relogin}
    </DraftProvider>
  );
}

/** The screen's name for the browser tab: the menu item («Склад», «Запросы КП»), the block, «Главная», «Моя карточка». */
function placeTitle(place: Place, principal: Principal | null, blocks: VisibleBlock[]): string {
  if (!principal) return "Вход";
  if (place.tsd) return "ТСД склада";
  if (place.harness) return place.harness.library ? "Библиотека компонентов" : `Чертёж жгута ${place.harness.project} ${place.harness.index}`;
  if (place.section === "cabinet") return blocks.find(({ id }) => id === place.block)?.title ?? "Главная";
  if (place.section === "card") return !place.user || place.user === principal.user.id ? "Моя карточка" : "Карточка сотрудника";
  if (place.section === "manualjobs") return "Журнал работ";
  if (place.section === "procurement") {
    const tab = procurementMenuTab(place.tab, !canAct(principal, "procurement"));
    return PROCUREMENT_TABS.find(([key]) => key === tab)?.[1] ?? "Снабжение";
  }
  return NAV.find(({ id }) => id === place.section)?.label ?? "Fraxis ERP";
}

/** How often the numbers of «Моя работа» are read again while the person works elsewhere. */
const TODAY_REFRESH_MS = 120_000;

/** Layers that own their Esc over the page: any window plus PageWindow's own list of popups, menus, lists and dialogs. */
const withoutHash = (href: string) => href.split("#")[0];
const ESC_LAYERS = `[data-page-window], ${FOREIGN_LAYER}`;

/** The width at which the sidebar becomes a drawer behind «☰» (styles.css, «Tablet and narrower»). */
const COMPACT_SHELL = "(max-width: 1280px), (pointer: coarse) and (max-width: 1600px)";

function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() => typeof window.matchMedia === "function" && window.matchMedia(query).matches);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const list = window.matchMedia(query);
    const update = () => setMatches(list.matches);
    update();
    list.addEventListener?.("change", update);
    return () => list.removeEventListener?.("change", update);
  }, [query]);
  return matches;
}

function NavButton({
  item,
  active,
  open,
  count,
}: {
  item: NavItem;
  active: boolean;
  open: (item: NavItem) => void;
  /** «Моя работа»: сколько дел ждёт на этом экране (0 и нет цифры — без значка). */
  count?: number;
}) {
  return (
    <button
      className={active ? "nav-item active" : "nav-item"}
      aria-current={active ? "page" : undefined}
      onClick={() => open(item)}
    >
      <span>{item.label}</span>
      {count ? <span className="nav-count" aria-label={`дел: ${count}`}>{count}</span> : null}
    </button>
  );
}

type VisibleBlock = ReturnType<typeof visibleBlocks>[number];

function BlockPage({
  principal,
  block,
  open,
  home,
}: {
  principal: Principal;
  block: VisibleBlock;
  open: (item: NavItem) => void;
  home: () => void;
}) {
  return (
    <section className="page">
      <button className="link-button back-link" onClick={home}>← Главная</button>
      <header className="page-header">
        <div><span className="eyebrow">Блок</span><h1>{block.title}</h1><p>{block.sub}</p></div>
      </header>
      <div className="tiles section-tiles">
        {block.items.map((item) => (
          <button className="tile section-tile" key={navKey(item)} onClick={() => open(item)} aria-label={item.label}>
            <span className="tile-body">
              <strong className="t-h">{item.label}</strong>
              {item.sub && <span className="t-sub">{item.sub}</span>}
              {isViewOnly(principal, item) && <span className="chip">только просмотр</span>}
            </span>
            <span className="tile-arrow" aria-hidden="true">→</span>
          </button>
        ))}
      </div>
    </section>
  );
}

