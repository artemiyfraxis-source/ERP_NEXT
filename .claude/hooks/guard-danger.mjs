// PreToolUse (Bash|PowerShell): the gate that holds even in bypassPermissions mode. Ported from
// SUPPLYMAP's guard-hard-donts.ps1 minus the GAS rules. Blocks via stdout JSON, exit 0 always
// (a non-zero exit reads as a broken hook and the command runs).
// Owner's sessions never get a confirmation window (owner 08.12.2026: «нет не хочу»): each rule either passes or denies.
//   - making the repo public                     -> deny (private repo, owner's data and pins)
//   - force-push to main                         -> deny (main is production; GitHub can't protect it)
//   - force-push / hard reset / clean / discard  -> owner: runs; other identities: ask (destroys unrecoverable work)
//   - live stock import without --dry-run        -> owner: deny (his own cut-over step); others: ask
//   - alembic downgrade                          -> owner: deny; others: ask (drops columns/tables with their data);
//     runs inside an isolated prod-copy rehearsal (each downgrading segment names compose project erp-reh*) — 04.12.2026
//   - not the owner's git identity: direct push to main, push.ps1, server ssh -> deny; unknown identity also
//     can't merge PRs or request a server update (main auto-deploys; Витя releases via PR — .claude/team/RULES.md)
import { execSync } from "node:child_process";
import { readFileSync } from "node:fs";

const OWNER_EMAIL = "artemiyfraxis@gmail.com";
const TEAM_EMAILS = [OWNER_EMAIL, "tektra.real.tektra@gmail.com"];
const TEAM_LOGINS = ["artemiyfraxis-source", "h4styq"];

let input;
try {
  input = JSON.parse(readFileSync(0, "utf8"));
} catch {
  process.exit(0);
}
const cmd = String(input.tool_input?.command ?? "");
if (!cmd) process.exit(0);

const decide = (permissionDecision, permissionDecisionReason) => {
  process.stdout.write(JSON.stringify({
    hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision, permissionDecisionReason },
  }));
  process.exit(0);
};
// A worker subagent never reaches the owner's local preview (API 8021, web 5176) — neither by naming those ports nor by
// leaving a demo / shot script or the dev server on its defaults, which ARE those ports (23.12.2026: a shot run
// without its API port had its proxy on 8021; owner on this guard: «реши сам»). Only `erp-worker` subagents: the hook
// input carries `agent_id` for a subagent and `agent_type` = the card's name; the main session is never touched.
if (input.agent_id && input.agent_type === "erp-worker") {
  const reserved = /(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])?:(?:8021|5176)\b|(?:--port|-p|\bport|ERP_API_PORT|ERP_WEB_PORT|-?ApiPort|-?WebPort)["']?[=\s:]+["']?(?:8021|5176)\b/i;
  if (reserved.test(cmd)) {
    decide("deny", "Порты 8021 и 5176 — локальный просмотр владельца. Возьми порты из брифа.");
  }
  const ownApi = /ERP_URL\s*=\s*["']?https?:\/\/[^\s"']*:\d+|ERP_API_PORT\s*=\s*["']?\d+|-ApiPort\s+\d+/i;
  const demoScript = /scripts[\\/]demo[\\/][\w-]+\.(?:mjs|sh|ps1|py)\b/;
  const devServer = /\bvite(?:\s+(?:dev|serve|preview))?(?=\s*(?:$|[;&|]|--))|\bnpm\s+run\s+(?:dev|preview)\b/;
  const ownWeb = /--port[=\s]+\d+|-WebPort\s+\d+/i;
  if (demoScript.test(cmd) && !ownApi.test(cmd)) {
    decide("deny", "Скрипт стенда или снимков без своего адреса уйдёт на 8021 (просмотр владельца). Назови порт из брифа: ERP_URL=http://127.0.0.1:<порт> или ERP_API_PORT=<порт>.");
  }
  if (devServer.test(cmd) && !(ownApi.test(cmd) && ownWeb.test(cmd))) {
    decide("deny", "Сервер разработки без своих портов встанет на 5176 с прокси на 8021 (просмотр владельца). Назови оба: ERP_API_PORT=<порт API> … --port <порт сайта> из брифа.");
  }
}
const git = (args) => {
  for (const cwd of [input.cwd, process.cwd()].filter(Boolean)) {
    try {
      return execSync(`git ${args}`, { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
    } catch {}
  }
  return "";
};
let email;
const userEmail = () => (email ??= git("config user.email").toLowerCase());
const isOwner = () => userEmail() === OWNER_EMAIL;
const touchesMain =
  /git\s+push\b[^|;&]*[\s:+](refs\/heads\/)?main(\s|$)/.test(cmd) ||
  (/git\s+push\b(?![^|;&]*\s[\w./-]+\s+[\w./:+-]+)/.test(cmd) && git("rev-parse --abbrev-ref HEAD") === "main");

if (/gh\s+repo\s+edit[^|;&]*--visibility[=\s]+public/.test(cmd)) {
  decide("deny", "Blocked by .claude/hooks/guard-danger.mjs: ERP_NEXT must stay private. Publishing it cannot be undone by flipping it back.");
}
const forcePush = /git\s+push[^|;&]*(--force(?!-with-lease)|\s-f\b|\s\+[\w/.-]+)/.test(cmd);
if (forcePush && touchesMain) {
  decide("deny", "Blocked by .claude/hooks/guard-danger.mjs: force-push to main rewrites production history (main auto-deploys and GitHub can't protect it). Fix main with a new PR.");
}
if ((forcePush || /git\s+(reset\s+--hard|clean\s+-[a-z]*f|checkout\s+--\s|restore\s+(--\s+)?\.(\s|$))/.test(cmd)) && !isOwner()) {
  decide("ask", "This git command discards work that is not recoverable from the working tree (force-push / hard reset / clean / discard local changes). Confirm the target and that nothing unpushed is lost.");
}
if (/import_stock(?![^|;&]*--dry-run)/.test(cmd)) {
  if (isOwner()) {
    decide("deny", "Blocked by .claude/hooks/guard-danger.mjs: a live stock import without --dry-run is the owner's own cut-over step. Run it with --dry-run, or give the owner the exact command to run himself.");
  }
  decide("ask", "Live stock import (WH-IMPORT) without --dry-run writes the warehouse into the database in ERP_DATABASE_URL. The real import is the owner's cut-over step: confirm the target DB.");
}
// A prod-copy rehearsal checks the downgrade on a throwaway compose project (RULES.md «Live-data protocol»). Exempt only
// when every command segment that downgrades names that project itself (`-p erp-reh*` / COMPOSE_PROJECT_NAME=erp-reh*);
// the live project `erp` / erp.sh is never exempt.
const downgrades = cmd.split(/&&|\|\||[;|\n]/).filter((s) => /alembic(\.exe)?\s+downgrade/.test(s));
const rehearsal =
  downgrades.length > 0 &&
  downgrades.every((s) => /(?:\s-p|--project-name)[\s=]+["']?erp-reh[\w-]*|COMPOSE_PROJECT_NAME=["']?erp-reh[\w-]*/.test(s)) &&
  !/erp\.sh|(?:\s-p|--project-name)[\s=]+["']?erp(?![\w-])/.test(cmd);
if (/alembic(\.exe)?\s+downgrade/.test(cmd) && !rehearsal) {
  if (isOwner()) {
    decide("deny", "Blocked by .claude/hooks/guard-danger.mjs: alembic downgrade drops columns/tables with their data. Downgrade only inside a prod-copy rehearsal (compose project erp-reh*); otherwise add a new forward migration.");
  }
  decide("ask", "alembic downgrade drops columns/tables together with their data. Confirm the target DB is a throwaway one.");
}

const ownerOnly = touchesMain || /push\.ps1|erp@|(?<!\d)100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}/.test(cmd);
const release = /gh\s+pr\s+merge|gh\s+workflow\s+run\s+[^|;&]*update-server/.test(cmd);
if ((ownerOnly || release) && !isOwner()) {
  if (ownerOnly) {
    decide("deny", "Blocked by .claude/hooks/guard-danger.mjs: direct push to main, push.ps1 and server ssh are the owner's. main auto-deploys to production — merge a PR with green CI instead, see .claude/team/RULES.md «Releasing».");
  }
  let team = TEAM_EMAILS.includes(userEmail());
  if (!team) {
    try {
      team = TEAM_LOGINS.includes(execSync("gh api user --jq .login", { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"], timeout: 10000 }).trim());
    } catch {}
  }
  if (!team) {
    decide("deny", "Blocked by .claude/hooks/guard-danger.mjs: neither git user.email nor the gh login is a known developer of this repo, and merging or updating the server releases to production.");
  }
}
