import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { InstrumentVnaControl } from "./InstrumentVnaControl";
import type { VnaControlAdapter, VnaControlCandidate, VnaControlView, VnaReferenceCurve, VnaWaitingCurve } from "./vnaControlApi";

/* Формы — как отвечает `vna_control_api.control_view`. */

const NEAR = { vswr_dev: 0.0018, vswr_limit: 0.0156, s21_dev_db: 0.012, s21_limit_db: 0.1 };
const adapter: VnaControlAdapter = { appointment: "a1", version: 2, id: "i4", number: "ВО.004", name: "Переход ADP1A-35F-35F", serial_number: "N0A104", appointed_at: "2026-12-16T09:00:00Z",
  appointed_by: "Орлов Д.", reason: "лучший из двух по КСВН", problems: [] };
const curve: VnaReferenceCurve = { ...NEAR, id: "k1", approved_at: "2026-12-16T13:00:00Z", approved_by: "Орлов Д.", reason: "первая кривая, меры в норме", measured_at: "2026-12-16T11:00:00Z",
  measured_by: "Петрова К.", ports: ["3,5 мм вилка, штырь (ВО.007)", "3,5 мм вилка, штырь (ВО.008)"], file: { id: "f1", name: "Эталонная кривая ВАЦ S50180, 16.12.2026, ВО.004.s2p" } };
const waiting: VnaWaitingCurve = { series: "r9", measured_at: "2026-12-23T11:00:00Z", measured_by: "Петрова К.", second: NEAR, third: { ...NEAR, vswr_dev: 0.0002 },
  change: { ...NEAR, vswr_dev: 0.0255 }, problem: "" };
const MAY = { allowed: true, refusal: "" };
const view = (extra: Partial<VnaControlView> = {}): VnaControlView => ({ instrument_id: "vna", applicable: true, limits_note: "Пределы предварительные — до сверки на стенде", adapter: null, curve: null,
  waiting: null, appoint: MAY, approve: null, history: [], ...extra });
const candidate = (number: string, extra: Partial<VnaControlCandidate> = {}): VnaControlCandidate => ({ id: `id-${number}`, number, name: "Переход ADP1A-35F-35F", serial_number: "N0A1", current: false, problems: [], ...extra });

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
/** `posts` — ответы на решения по порядку; чтение отвечает последним `reads`, пока решение не принято. */
function serve({ reads, posts = [], candidates = [] }: { reads: VnaControlView[]; posts?: Response[]; candidates?: VnaControlCandidate[] }) {
  const read = [...reads], sent = [...posts];
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => init?.method === "POST" ? sent.shift()! : String(url).endsWith("/candidates") ? json({ candidates })
    : json(read.length > 1 ? read.shift() : read[0]));
}
const posted = (fetch: ReturnType<typeof serve>) => fetch.mock.calls.filter(([, init]) => init?.method === "POST").map(([url, init]) => [String(url), JSON.parse(String(init!.body))]);
const show = (onApproved = vi.fn()) => { render(<InstrumentVnaControl instrumentId="vna" refreshKey={0} onApproved={onApproved} />); return onApproved; };
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole("button", { name })); });
const answer = async (reason: string, action: string) => { fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: reason } }); await press(action); };
const section = async () => {
  const found = await screen.findByRole("region", { name: "Контрольный переход" });
  await vi.waitFor(() => expect(found).toHaveAttribute("aria-busy", "false"));
  return found;
};
const fact = (label: string) => screen.getByText(label, { selector: "dt" }).nextElementSibling;

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("nothing is appointed: the superadministrator picks an adapter that fits, says why and learns what comes next", async () => {
  const first = view({ adapter });
  const fetch = serve({ reads: [view()], posts: [json(first)], candidates: [candidate("ВО.003", { problems: ["статус «Не используется»", "нет зав. №"] }), candidate("ВО.004")] });
  show();
  expect(within(await section()).getByText("Не назначен")).toBeInTheDocument();
  await press("Назначить…");
  const dialog = screen.getByRole("dialog", { name: "Назначить контрольный переход" });
  expect(await within(dialog).findByText("статус «Не используется»; нет зав. №")).toHaveClass("tone-warn");
  expect(within(dialog).queryByRole("button", { name: "Назначить ВО.003" })).toBeNull();
  await press("Назначить ВО.004");
  const question = screen.getByRole("dialog", { name: "Назначить ВО.004 контрольным переходом?" });
  expect(question).toHaveTextContent("Дальше — снять его эталонную кривую на рабочем месте ВАЦ: без неё еженедельной проверки нет.");
  await answer("мало", "Назначить");
  expect(within(question).getByRole("alert")).toHaveTextContent("Не короче 10 знаков");
  await answer("лучший из двух по КСВН", "Назначить");
  expect(posted(fetch)).toEqual([["/api/production/instruments/vna/control-adapter", { adapter_id: "id-ВО.004", reason: "лучший из двух по КСВН", current: null }]]);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText("Контрольный переход — ВО.004. Снимите его эталонную кривую на рабочем месте ВАЦ.")).toBeInTheDocument();
  expect(fact("Переход")).toHaveTextContent("ВО.004 · Переход ADP1A-35F-35F");
  expect(fact("Назначен")).toHaveTextContent(/^16\.12\.2026.*, Орлов Д\.$/);
  expect(fact("Эталонная кривая")).toHaveTextContent("Ещё не снята: рабочее место ВАЦ → «Проверки ВАЦ» → «Снять кривую» — еженедельной проверки без неё нет");
});

it("a replacement says that the curve goes with the old adapter, and goes by the appointment that was on the screen", async () => {
  const seen = view({ adapter, curve });
  const conflict = json({ detail: "Контрольный переход изменён другим пользователем — обновите экран" }, 409);
  const now = view({ adapter: { ...adapter, appointment: "a2", version: 1, number: "ВО.012" }, curve: null });
  const fetch = serve({ reads: [seen, now], posts: [conflict, json(view({ adapter: { ...adapter, number: "ВО.013" } }))], candidates: [candidate("ВО.004", { current: true }), candidate("ВО.013")] });
  show();
  await section();
  await press("Сменить…");
  const dialog = screen.getByRole("dialog", { name: "Сменить контрольный переход" });
  expect(await within(dialog).findByText("назначен сейчас")).toBeInTheDocument();
  await press("Назначить ВО.013");
  expect(screen.getByRole("dialog", { name: "Сменить контрольный переход на ВО.013?" })).toHaveTextContent(
    "Кривая перехода ВО.004 перестанет действовать: еженедельной проверки не будет, пока не снимут и не утвердят новую.");
  await answer("куплен второй переход", "Сменить");
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Контрольный переход изменён другим пользователем");   // в окне, а не под ним
  await press("Назначить ВО.013");
  expect(screen.getByRole("textbox", { name: "Причина" })).toHaveValue("куплен второй переход");
  await press("Сменить");
  expect(posted(fetch).map(([, body]) => body.current)).toEqual([{ id: "a1", version: 2 }, { id: "a2", version: 1 }]);   // вторая попытка — по тому, что в базе
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("a waiting curve is approved by its numbers, with a reason, and the journal is read again", async () => {
  const approved = view({ adapter, curve });
  const fetch = serve({ reads: [view({ adapter, curve: { ...curve, id: "k0" }, waiting, approve: MAY })], posts: [json({ detail: "Эталонную кривую уже заменили — обновите карточку" }, 409), json(approved)] });
  const onApproved = show();
  const block = await screen.findByRole("group", { name: "Кривая ждёт утверждения" });
  expect(block).toHaveTextContent(/Новая кривая ждёт утверждения — снята 23\.12\.2026.*, Петрова К\./);
  const rows = within(block).getAllByRole("row").slice(1).map((row) => [...row.children].map((cell) => cell.textContent?.replaceAll("\u00a0", " ")));
  expect(rows).toEqual([["Подключение 2 с первым", "0,0018 ≤ 0,0156", "0,012 ≤ 0,100", "в пределах"], ["Подключение 3 со средним первых двух", "0,0002 ≤ 0,0156", "0,012 ≤ 0,100", "в пределах"],
    ["Новая кривая с действующей", "0,0255 > 0,0156", "0,012 ≤ 0,100", "изменилась"]]);
  expect(within(block).getByRole("cell", { name: /^0,0255 >\s0,0156$/ })).toHaveClass("tone-warn");   // для новой кривой это не ошибка
  expect(block).toHaveTextContent("Пределы предварительные — до сверки на стенде");
  await press("Утвердить кривую…");
  expect(screen.getByRole("dialog", { name: "Утвердить эталонную кривую?" })).toHaveTextContent(
    "С ней будут сравнивать переход ВО.004 каждую неделю. Прежняя кривая перестанет действовать. Третье подключение запишется в журнал первой проверкой по ней.");
  await answer("переход уронили, меры в норме", "Утвердить");
  expect(await screen.findByText("Эталонную кривую уже заменили — обновите карточку")).toBeInTheDocument();
  expect(onApproved).not.toHaveBeenCalled();
  await press("Утвердить кривую…");
  expect(screen.getByRole("textbox", { name: "Причина" })).toHaveValue("переход уронили, меры в норме");
  await press("Утвердить");
  expect(posted(fetch)[1]).toEqual(["/api/production/instruments/vna/reference-curve", { series: "r9", reason: "переход уронили, меры в норме", current: "k0" }]);
  expect(screen.getByText("Эталонная кривая утверждена: еженедельные проверки сравнивают с ней.")).toBeInTheDocument();
  expect(onApproved).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("group", { name: "Кривая ждёт утверждения" })).toBeNull();
  expect(fact("Эталонная кривая")).toHaveTextContent(/^снята 16\.12\.2026.*, Петрова К\. · файл \.s2p$/);
  expect(within(fact("Эталонная кривая") as HTMLElement).getByRole("link")).toHaveAttribute("href", expect.stringContaining("/instruments/i4/files/f1"));
  expect(fact("Снята на разъёмах")).toHaveTextContent("порт 1 — 3,5 мм вилка, штырь (ВО.007); порт 2 — 3,5 мм вилка, штырь (ВО.008)");
});

it("whoever approves sees how many times the curve was taken before: under the numbers and in the question", async () => {
  serve({ reads: [view({ adapter, waiting: { ...waiting, before: { abandoned: 3, disagreed: 1, replaced: 2 } }, approve: MAY })] });
  show();
  const told = "Съёмок до этой: брошено незаконченными — 3, подключения разошлись — 1, снято и переснято — 2.";
  expect(within(await section()).getByText(told)).toHaveClass("tone-warn");
  await press("Утвердить кривую…");
  expect(screen.getByRole("dialog", { name: "Утвердить эталонную кривую?" })).toHaveTextContent(told);
  cleanup();
  serve({ reads: [view({ adapter, waiting: { ...waiting, before: { abandoned: 0, disagreed: 2, replaced: 0 } }, approve: MAY })] });
  show();
  expect(within(await section()).getByText("Съёмок до этой: подключения разошлись — 2.")).toBeInTheDocument();
});

it.each([["the first one", { abandoned: 0, disagreed: 0, replaced: 0 }, true], ["a server that does not say", undefined, false]])("no captures before: %s", async (_, before, told) => {
  serve({ reads: [view({ adapter, waiting: { ...waiting, ...(before && { before }) }, approve: MAY })] });
  show();
  const found = await section();
  expect(within(found).queryByText("Снята с первого раза.") !== null).toBe(told);
  expect(found).not.toHaveTextContent("Съёмок до этой");
  await press("Утвердить кривую…");
  expect(screen.getByRole("dialog", { name: "Утвердить эталонную кривую?" })).not.toHaveTextContent("Съёмок до этой");
});

it("the first curve waits: nothing to compare it with yet, and why it may not be approved now", async () => {
  serve({ reads: [view({ adapter, waiting: { ...waiting, change: null, problem: "ежемесячная проверка ВАЦ мерами 6650F27 просрочена" }, approve: MAY })] });
  show();
  const block = await screen.findByRole("group", { name: "Кривая ждёт утверждения" });
  expect(within(block).getAllByRole("row")).toHaveLength(3);
  expect(within(block).getByRole("button", { name: "Утвердить кривую…" })).toBeDisabled();
  expect(within(block).getByText("Сейчас нельзя: ежемесячная проверка ВАЦ мерами 6650F27 просрочена")).toHaveClass("tone-warn");
  expect(fact("Эталонная кривая")).toHaveTextContent("Ещё не утверждена — еженедельной проверки без неё нет");
});

it("an administrator sees whom to ask, everybody else only what is in force", async () => {
  serve({ reads: [view({ adapter, waiting, appoint: { allowed: false, refusal: "Назначает суперадминистратор" }, approve: { allowed: false, refusal: "Утверждает суперадминистратор" } })] });
  show();
  await section();
  expect(screen.getByRole("button", { name: "Сменить…" })).toBeDisabled();
  expect(screen.getByText("Назначает суперадминистратор")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Утвердить кривую…" })).toBeDisabled();
  expect(screen.getByText("Утверждает суперадминистратор")).toBeInTheDocument();
  cleanup(); vi.restoreAllMocks();
  serve({ reads: [view({ adapter, waiting, appoint: null, approve: null })] });
  show();
  await section();
  expect(screen.queryByRole("button")).toBeNull();
});

it("an adapter that no longer fits is said in the card; what was before is kept under a fold", async () => {
  const history = [{ what: "adapter" as const, number: "ВО.003", since: "2026-11-01T09:00:00Z", until: "2026-12-16T09:00:00Z", by: "Орлов Д.", reason: "первый переход", closed_by: "Орлов Д.", closed_reason: "ВО.004 лучше" },
    { what: "curve" as const, number: "ВО.003", since: "2026-11-02T09:00:00Z", until: "2026-12-16T09:00:00Z", by: "Орлов Д.", reason: "первая кривая", closed_by: "Орлов Д.", closed_reason: null }];
  serve({ reads: [view({ adapter: { ...adapter, problems: ["статус «Не используется»", "нет зав. №"] }, curve, history })] });
  show();
  await section();
  expect(within(fact("Проверять им нельзя") as HTMLElement).getByText("статус «Не используется»; нет зав. №")).toHaveClass("tone-danger");
  expect(screen.queryByText(/первый переход/)).toBeNull();
  await press("Прежние переходы и кривые · 2");
  expect(screen.getByText(/^· Переход ВО\.003\. Назначил Орлов Д\.: первый переход\. Сменил Орлов Д\.: ВО\.004 лучше$/)).toBeInTheDocument();
  expect(screen.getByText(/^· Кривая перехода ВО\.003\. Утвердил Орлов Д\.: первая кривая$/)).toBeInTheDocument();
});

it("a server without this part shows nothing, a card of another program neither, and a failure is said with a way to try again", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: "Not Found" }, 404));
  const old = render(<InstrumentVnaControl instrumentId="vna" refreshKey={0} onApproved={vi.fn()} />);
  await vi.waitFor(() => expect(old.container).toBeEmptyDOMElement());
  old.unmount();
  fetch.mockImplementation(async () => json(view({ applicable: false })));
  const arinst = render(<InstrumentVnaControl instrumentId="arinst" refreshKey={0} onApproved={vi.fn()} />);
  await vi.waitFor(() => expect(arinst.container).toBeEmptyDOMElement());
  arinst.unmount();
  fetch.mockImplementation(async () => json({ detail: "База занята" }, 503));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("База занята");
  fetch.mockImplementation(async () => json(view({ adapter })));
  await press("Повторить");
  expect(fact("Переход")).toHaveTextContent("ВО.004");
  expect(screen.queryByRole("alert")).toBeNull();
});
