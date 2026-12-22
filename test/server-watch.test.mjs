import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { join } from "node:path";
import { test } from "node:test";

import { RETRY_DELAYS_MS, healthProblem, lanProblem, watch } from "../scripts/ops/server-watch.mjs";

const script = join(import.meta.dirname, "..", "scripts", "ops", "server-watch.mjs");
const base = "https://erp.example.test";
const now = Date.parse("2026-12-22T12:00:00Z");

const answer = (body, status = 200) => ({ status, body: typeof body === "string" ? body : JSON.stringify(body) });
const lan = (changes = {}) => answer({
  ok: true, at: "2026-12-22T11:59:00Z", ms: 12, cert_days_left: 60, dns: "lan", message: "", ...changes,
});

test("health: only a 200 with ok is healthy", () => {
  assert.equal(healthProblem(answer({ ok: true, revision: "0001" })), null);
  assert.match(healthProblem(answer({ ok: false }, 503)), /HTTP 503/);
  assert.match(healthProblem(answer("", 502)), /HTTP 502/);
  assert.match(healthProblem({ error: "ENOTFOUND" }), /не отвечает.*ENOTFOUND/);
  assert.match(healthProblem(answer("<html>login</html>")), /отвечает не ERP/);
  assert.match(healthProblem(answer("null")), /отвечает не ERP/);
});

test("lan status: a good file passes", () => {
  assert.equal(lanProblem(lan(), now), null);
});

test("lan status: 404 means the LAN listener is not configured", () => {
  assert.equal(lanProblem(answer("Not Found", 404), now), null);
});

test("lan status: ok false fails and carries the server's note", () => {
  assert.match(lanProblem(lan({ ok: false, message: "контейнер не поднялся" }), now), /не работает \(контейнер не поднялся\)/);
  assert.match(lanProblem(lan({ ok: false }), now), /по локальной сети цеха не работает$/);
});

test("lan status: the server's note is printed on one line and without addresses", () => {
  const line = lanProblem(lan({
    ok: false,
    message: "curl https://erp.example.test/api/health\n10.1.2.3:443 fd7a:115c:a1e0::1 host.tail0000.ts.net в 10:18:00",
  }), now);
  assert.doesNotMatch(line, /example|10\.1\.2\.3|fd7a|tail0000|\n/);
  assert.match(line, /\[адрес\].*10:18:00/);
});

test("lan status: older than 10 minutes fails", () => {
  assert.equal(lanProblem(lan({ at: "2026-12-22T11:50:00Z" }), now), null);
  assert.match(lanProblem(lan({ at: "2026-12-22T11:49:00Z" }), now), /не обновлялся 11 мин/);
  assert.match(lanProblem(lan({ at: undefined }), now), /нет времени проверки/);
  assert.match(lanProblem(lan({ at: "вчера" }), now), /нет времени проверки/);
});

test("lan status: a certificate with less than 14 days fails", () => {
  assert.equal(lanProblem(lan({ cert_days_left: 14 }), now), null);
  assert.match(lanProblem(lan({ cert_days_left: 13 }), now), /осталось дней: 13/);
  assert.match(lanProblem(lan({ cert_days_left: 0 }), now), /осталось дней: 0/);
  assert.equal(lanProblem(lan({ cert_days_left: null }), now), null);
});

test("lan status: dns other fails", () => {
  assert.match(lanProblem(lan({ dns: "other" }), now), /dns: other/);
  assert.equal(lanProblem(lan({ dns: undefined }), now), null);
});

test("lan status: every problem is named in one line", () => {
  const line = lanProblem(lan({ ok: false, cert_days_left: 3, dns: "other" }), now);
  assert.match(line, /не работает.*осталось дней: 3.*dns: other/);
});

test("lan status: an unreadable or broken file fails", () => {
  assert.match(lanProblem(answer("", 500), now), /не читается.*HTTP 500/);
  assert.match(lanProblem({ error: "ECONNRESET" }, now), /не читается.*ECONNRESET/);
  assert.match(lanProblem(answer("<html></html>"), now), /не JSON/);
});

// A stub server: each call takes the next step for its path, the last one repeats.
function stub(health, status = [[404, ""]]) {
  const calls = [];
  const pauses = [];
  const steps = { "/api/health?db=1": [...health], "/lan-status.json": [...status] };
  return {
    calls,
    pauses,
    options: {
      now: () => now,
      sleep: async (ms) => pauses.push(ms),
      fetch: async (url) => {
        calls.push(url.href);
        const queue = steps[url.pathname + url.search];
        const step = queue.length > 1 ? queue.shift() : queue[0];
        if (step instanceof Error) throw step;
        return new Response(step[1], { status: step[0] });
      },
    },
  };
}

test("retry: five tries with growing pauses, stops at the first good one", async () => {
  const down = new TypeError("fetch failed", { cause: { code: "ECONNREFUSED" } });
  const good = [200, '{"ok": true}'];

  const dead = stub([down]);
  assert.match(await watch(base, dead.options), /ECONNREFUSED/);
  assert.equal(dead.calls.length, 5);
  assert.deepEqual(dead.pauses, RETRY_DELAYS_MS);
  assert.ok(dead.pauses.every((ms, i) => i === 0 || ms > dead.pauses[i - 1]));

  const restarting = stub([down, [502, ""], good]);
  assert.equal(await watch(base, restarting.options), null);
  assert.deepEqual(restarting.pauses, RETRY_DELAYS_MS.slice(0, 2));
  assert.deepEqual(restarting.calls.slice(-2), [`${base}/api/health?db=1`, `${base}/lan-status.json`]);

  const lastTry = stub([down, down, down, down, good]);
  assert.equal(await watch(base, lastTry.options), null);

  const bad = [200, JSON.stringify({ ok: false, at: "2026-12-22T12:00:00Z" })];
  const repaired = stub([good], [bad, [404, ""]]);
  assert.equal(await watch(base, repaired.options), null);
  const broken = stub([good], [bad]);
  assert.match(await watch(base, broken.options), /локальной сети/);
  assert.equal(broken.pauses.length, 4);
});

test("retry: a timeout is named without the address", async () => {
  const slow = stub([new DOMException("aborted", "TimeoutError")]);
  assert.equal(await watch(base, slow.options), "ERP не отвечает или не работает база: нет ответа за 15 с");
});

function run(url) {
  return spawnSync(process.execPath, [script], {
    encoding: "utf8",
    env: { ...process.env, ERP_WATCH_URL: url },
    timeout: 15000,
  });
}

test("script: without the variable the run is green and says so", () => {
  const result = run("");
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /^::notice .*ERP_WATCH_URL/);
});

test("script: a malformed variable fails at once and is not echoed", () => {
  const result = run("erp.example.test");
  assert.equal(result.status, 1, result.stderr);
  assert.match(result.stdout, /^::error .*задана неверно/);
  assert.doesNotMatch(result.stdout, /erp\.example/);
});
