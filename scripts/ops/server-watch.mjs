// Off-server watch of the shop ERP (.github/workflows/server-watch.yml): a non-zero exit fails the run and GitHub
// sends mail about it. ERP_WATCH_URL (a repository variable) is the server's public address. Checked: /api/health?db=1
// and /lan-status.json {ok, at, ms, cert_days_left, dns, message}, which the server's LAN timer writes; 404 there means
// the LAN listener is not configured. The run log is public: print no address and nothing taken from a fetch error
// except its code.
import { resolve } from "node:path";

// Five tries, 150 s of pauses: longer than the api restart of a release and two runs of the server's one-minute timer.
export const RETRY_DELAYS_MS = [10_000, 20_000, 40_000, 80_000];
const TIMEOUT_MS = 15_000;
const STALE_MINUTES = 10;
const MIN_CERT_DAYS = 14;

// An answer is {status, body} or, when nothing came back, {error: code}.
const failure = (answer) => answer.error ?? `HTTP ${answer.status}`;

function json(body) {
  try {
    const value = JSON.parse(body);
    return value && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}

// The server's own note, on one line and with anything that looks like an address cut out.
const safe = (text) => String(text ?? "")
  .replace(/https?:\/\/\S+|\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[0-9a-f]{1,4}(?::[0-9a-f]{0,4}){3,}|\b[\w-]+(?:\.[\w-]+)*\.(?:net|local)\b/gi, "[адрес]")
  .replace(/\s+/g, " ")
  .trim()
  .slice(0, 200);

export function healthProblem(answer) {
  if (answer.status !== 200) return `ERP не отвечает или не работает база: ${failure(answer)}`;
  return json(answer.body)?.ok === true ? null : "по адресу сервера отвечает не ERP: в ответе проверки нет ok";
}

export function lanProblem(answer, now) {
  if (answer.status === 404) return null;
  if (answer.status !== 200) return `не читается статус локальной сети: ${failure(answer)}`;
  const status = json(answer.body);
  if (!status) return "статус локальной сети повреждён: это не JSON";
  const problems = [];
  if (status.ok !== true) {
    const note = safe(status.message);
    problems.push(`вход по локальной сети цеха не работает${note ? ` (${note})` : ""}`);
  }
  const age = (now - Date.parse(status.at)) / 60_000;
  if (Number.isNaN(age)) problems.push("в статусе локальной сети нет времени проверки");
  else if (age > STALE_MINUTES) problems.push(`статус локальной сети не обновлялся ${Math.floor(age)} мин`);
  if (typeof status.cert_days_left === "number" && status.cert_days_left < MIN_CERT_DAYS) {
    problems.push(`сертификату сервера осталось дней: ${status.cert_days_left}`);
  }
  if (status.dns === "other") problems.push("имя сервера в цехе ведёт на чужой адрес (dns: other)");
  return problems.join("; ") || null;
}

async function get(fetch, url) {
  try {
    const response = await fetch(url, { signal: AbortSignal.timeout(TIMEOUT_MS) });
    return { status: response.status, body: await response.text() };
  } catch (error) {
    if (error.name === "TimeoutError") return { error: `нет ответа за ${TIMEOUT_MS / 1000} с` };
    return { error: error.cause?.code ?? error.cause?.errors?.[0]?.code ?? error.name };
  }
}

// null when everything is fine, else one line about what was still wrong on the last try.
export async function watch(base, {
  fetch = globalThis.fetch,
  sleep = (ms) => new Promise((done) => setTimeout(done, ms)),
  now = Date.now,
} = {}) {
  for (let attempt = 0; ; attempt += 1) {
    const problem = healthProblem(await get(fetch, new URL("/api/health?db=1", base)))
      ?? lanProblem(await get(fetch, new URL("/lan-status.json", base)), now());
    if (!problem || attempt === RETRY_DELAYS_MS.length) return problem;
    await sleep(RETRY_DELAYS_MS[attempt]);
  }
}

async function main() {
  const base = (process.env.ERP_WATCH_URL ?? "").trim();
  if (!base) {
    console.log("::notice title=Проверка сервера::Проверка выключена: не задана переменная репозитория ERP_WATCH_URL.");
    return;
  }
  const problem = /^https?:\/\//i.test(base) && URL.canParse(base)
    ? await watch(base)
    : "переменная ERP_WATCH_URL задана неверно: нужен адрес вида https://имя-сервера";
  if (!problem) {
    console.log("Сервер в порядке.");
    return;
  }
  console.log(`::error title=Проверка сервера::${problem.replaceAll("%", "%25")}`);
  process.exitCode = 1;
}

if (process.argv[1] && resolve(process.argv[1]) === import.meta.filename) await main();
