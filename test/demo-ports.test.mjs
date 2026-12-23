// Стенд, скрипты снимков и dev/preview Vite из рабочей папки исполнителя не берут порты просмотра владельца
// (8021/5176) по умолчанию; в остальных папках всё как было.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { chmodSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";

import { isWorkerRoot, rootOfConfig } from "../frontend/workerPorts.mjs";

const repo = resolve(import.meta.dirname, "..");
const temp = mkdtempSync(join(tmpdir(), "erp-ports-"));
after(() => rmSync(temp, { recursive: true, force: true }));

function write(path, text) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, text);
}

/** Copy of the scripts under a root of the given shape; playwright and httpx are stubs that print the address. */
function fakeRoot(name) {
  const root = join(temp, name);
  cpSync(join(repo, "scripts", "demo"), join(root, "scripts", "demo"), { recursive: true });
  cpSync(join(repo, "frontend", "workerPorts.mjs"), join(root, "frontend", "workerPorts.mjs"));
  // seed_demo.py reads this fixture on import.
  const fixture = join("backend", "tests", "techcards", "fixtures", "current-etk.json");
  cpSync(join(repo, fixture), join(root, fixture));
  write(join(root, "node_modules", "playwright", "index.js"), `
    const spy = () => new Proxy(function () {}, {
      get: (_target, key) => (key === "then" ? undefined : spy()),
      apply: (_target, _self, args) => {
        if (typeof args[0] === "string" && args[0].startsWith("http")) { console.log("URL " + args[0]); process.exit(0); }
        return spy();
      },
    });
    module.exports = { chromium: spy() };
  `);
  write(join(root, "scripts", "demo", "httpx.py"),
    'class TransportError(Exception): pass\nclass Client:\n    def __init__(self, base_url, **kw):\n        print("URL " + base_url); raise SystemExit(0)\n');
  return root;
}

const worker = fakeRoot(".claude/worktrees/agent-x");
const sibling = fakeRoot("erp-wt-foo");
const owner = fakeRoot("main/ERP_NEXT");
const foreign = fakeRoot("foreign checkout");
// An owner session in a named worktree is not a worker.
const named = fakeRoot(".claude/worktrees/vna-rg174-1217");

function cleanEnv(extra) {
  const env = { ...process.env };
  for (const key of ["ERP_URL", "ERP_API_PORT", "ERP_WEB_PORT", "DEMO_BASE", "ERP_DATABASE_URL", "VITEST"]) delete env[key];
  return { ...env, SHOTS_DIR: join(temp, "shots"), PYTHONUTF8: "1", ...extra };
}

function run(command, args, { env = {}, cwd = temp } = {}) {
  const done = spawnSync(command, args, { cwd, env: cleanEnv(env), encoding: "utf8", timeout: 60_000 });
  return { status: done.status, out: done.stdout, err: done.stderr };
}

function assertRefusal(result, setting) {
  assert.equal(result.status, 1, result.out + result.err);
  const lines = result.err.trim().split(/\r?\n/);
  assert.equal(lines.length, 1, result.err);
  assert.ok(lines[0].startsWith("Рабочая папка исполнителя: задайте " + setting), lines[0]);
  assert.ok(lines[0].endsWith("порты по умолчанию 8021/5176 заняты просмотром владельца"), lines[0]);
}

test("path rule: only a worker worktree", () => {
  assert.equal(isWorkerRoot("C:\\p\\ERP_NEXT\\.claude\\worktrees\\agent-x", "win32"), true);
  assert.equal(isWorkerRoot("C:\\p\\ERP_NEXT\\.Claude\\Worktrees\\agent-x\\", "win32"), true);
  assert.equal(isWorkerRoot("/home/u/ERP-WT-foo/", "win32"), true);
  assert.equal(isWorkerRoot("/home/u/erp-wt-foo", "linux"), true);
  assert.equal(isWorkerRoot("/home/u/ERP-WT-foo", "linux"), false);
  assert.equal(isWorkerRoot("C:\\Users\\u\\Projects\\ERP_NEXT", "win32"), false);
  assert.equal(isWorkerRoot("/home/u/erp-wt-foo/nested-clone", "linux"), false);
  assert.equal(isWorkerRoot("/srv/fraxis-erp", "linux"), false);
  assert.equal(isWorkerRoot("C:\\p\\ERP_NEXT\\.claude\\worktrees\\vna-rg174-1217", "win32"), false);
  assert.equal(isWorkerRoot("/home/u/ERP_NEXT/.claude/worktrees/agent-x/nested", "linux"), false);
  assert.equal(isWorkerRoot("/home/u/agent-x", "linux"), false);
});

test("repository root from the config's file URL", () => {
  const root = (url) => rootOfConfig(url);
  assert.equal(root("file:///C:/Users/%D0%90%D1%80%D1%82%20%D0%92/ERP_NEXT/.claude/worktrees/agent-x/frontend/vite.config.ts"),
    "C:/Users/Арт В/ERP_NEXT/.claude/worktrees/agent-x/");
  assert.equal(root("file:///home/u/a%20b/100%25/erp-wt-%23x/frontend/vite.config.ts"), "/home/u/a b/100%/erp-wt-#x/");
  // A literal «%41» in a folder name is escaped as %2541 and decoded once.
  assert.equal(root("file:///srv/%2541/frontend/vite.config.ts"), "/srv/%41/");
  const real = join(worker, "frontend", "vite.config.ts");
  assert.equal(resolve(root(pathToFileURL(real).href)), worker);
});

const SHOTS = ["shoot", "audit-fit", "shoot-vswr", "shoot-vna-bench", "shoot-vna-config", "shoot-vna-picker", "shoot-pf-scheme"];
const shotArgs = (name) => ({
  shoot: ["cabinet"],
  "shoot-pf-scheme": ["--out", join(temp, "pf"), "p/kb"],
})[name] ?? [];

for (const name of SHOTS) {
  test(`${name}.mjs: refuses in a worker worktree, unchanged elsewhere`, () => {
    const shoot = (root, url, extra = []) =>
      run(process.execPath, [join(root, "scripts", "demo", `${name}.mjs`), ...extra, ...shotArgs(name)],
        { env: url ? { ERP_URL: url } : {}, cwd: root });
    for (const root of [worker, sibling]) assertRefusal(shoot(root), "ERP_URL=");
    assertRefusal(shoot(worker, "http://127.0.0.1:8021"), "ERP_URL=");
    assertRefusal(shoot(worker, "http://localhost:5176/"), "ERP_URL=");
    assert.match(shoot(worker, "http://127.0.0.1:8300").out, /^URL http:\/\/127\.0\.0\.1:8300\//m);
    for (const root of [owner, foreign, named]) assert.match(shoot(root).out, /^URL http:\/\/127\.0\.0\.1:8021\//m);
  });
}

test("shoot-pf-scheme.mjs: --url counts as the given address", () => {
  const shoot = (url) => run(process.execPath,
    [join(worker, "scripts", "demo", "shoot-pf-scheme.mjs"), "--url", url, ...shotArgs("shoot-pf-scheme")]);
  assert.match(shoot("http://127.0.0.1:8300").out, /^URL http:\/\/127\.0\.0\.1:8300\//m);
  assertRefusal(shoot("http://127.0.0.1:8021"), "ERP_URL=");
});

const python = ["python3", "python"].find((name) => spawnSync(name, ["-c", "import sys"]).status === 0);

test("seed_demo.py: refuses in a worker worktree, unchanged elsewhere", { skip: !python && "no python" }, () => {
  const seed = (root, base) => run(python, [join(root, "scripts", "demo", "seed_demo.py")], { env: base ? { DEMO_BASE: base } : {} });
  for (const root of [worker, sibling]) assertRefusal(seed(root), "DEMO_BASE=");
  assertRefusal(seed(worker, "http://127.0.0.1:8021"), "DEMO_BASE=");
  assert.match(seed(worker, "http://127.0.0.1:8300").out, /^URL http:\/\/127\.0\.0\.1:8300$/m);
  for (const root of [owner, foreign, named]) assert.match(seed(root).out, /^URL http:\/\/127\.0\.0\.1:8021$/m);
});

// System32\bash.exe on Windows is WSL: only Git Bash runs the script as a worker would.
const bash = process.platform === "win32"
  ? ["C:/Program Files/Git/bin/bash.exe"].find(existsSync)
  : "bash";

test("run-demo.sh: refuses in a worker worktree, unchanged elsewhere", { skip: !bash && "no bash" }, () => {
  const bin = join(temp, "bin");
  write(join(bin, "npx"), "#!/bin/sh\nexit 0\n");
  chmodSync(join(bin, "npx"), 0o755);
  const demo = (root, port) => {
    const python = join(root, "backend", ".venv", "bin", "python");
    write(python, '#!/bin/sh\ncase "$*" in *alembic*) echo "URL $DEMO_BASE"; exit 3 ;; esac\n');
    chmodSync(python, 0o755);
    mkdirSync(join(root, "frontend", "node_modules"), { recursive: true });
    const path = `${bin}${process.platform === "win32" ? ";" : ":"}${process.env.PATH ?? process.env.Path}`;
    return run(bash, [join(root, "scripts", "demo", "run-demo.sh").replaceAll("\\", "/")],
      { env: { PATH: path, ...(port ? { ERP_API_PORT: port } : {}) } });
  };
  for (const root of [worker, sibling]) assertRefusal(demo(root), "ERP_API_PORT=");
  assertRefusal(demo(worker, "8021"), "ERP_API_PORT=");
  assertRefusal(demo(worker, "5176"), "ERP_API_PORT=");
  assert.match(demo(worker, "8300").out, /^URL http:\/\/127\.0\.0\.1:8300$/m);
  for (const root of [owner, foreign, named]) assert.match(demo(root).out, /^URL http:\/\/127\.0\.0\.1:8021$/m);
});

test("run-demo.ps1: refuses without both ports; -WebPort starts the web server there",
  { skip: process.platform !== "win32" && "Windows PowerShell" }, () => {
    // Everything that would install, listen or wait is replaced by a function; python.exe is an empty stub.
    const stub = join(temp, "stub.exe");
    execFileSync("powershell", ["-NoProfile", "-Command",
      `Add-Type -TypeDefinition 'class P { static void Main() {} }' -OutputAssembly '${stub}' -OutputType ConsoleApplication`]);
    const harness = join(temp, "harness.ps1");
    write(harness, [
      "function Start-Process { param([Parameter(Position=0)]$FilePath, $ArgumentList, $WorkingDirectory, [switch]$PassThru)",
      "  Write-Host \"START $FilePath $ArgumentList\" }",
      "function Invoke-RestMethod {}",
      "function Start-Sleep {}",
      "function npm {}",
      "$rest = @{}; for ($i = 1; $i -lt $args.Count; $i += 2) { $rest[$args[$i].TrimStart('-')] = [int]$args[$i + 1] }",
      "& $args[0] @rest",
      "exit $LASTEXITCODE",
    ].join("\r\n"));
    const demo = (root, ...ports) => {
      mkdirSync(join(root, "backend", ".venv", "Scripts"), { recursive: true });
      cpSync(stub, join(root, "backend", ".venv", "Scripts", "python.exe"));
      mkdirSync(join(root, "frontend", "node_modules"), { recursive: true });
      return run("powershell", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", harness,
        join(root, "scripts", "demo", "run-demo.ps1"), ...ports]);
    };
    const refused = (result) => {
      assertRefusal(result, "-ApiPort <порт из брифа> -WebPort <порт из брифа>");
      assert.doesNotMatch(result.out, /START/);
    };
    refused(demo(worker));
    refused(demo(sibling, "-ApiPort", "8300"));
    refused(demo(worker, "-WebPort", "5500"));
    refused(demo(worker, "-ApiPort", "8021", "-WebPort", "5500"));
    refused(demo(worker, "-ApiPort", "8300", "-WebPort", "5176"));
    const own = demo(worker, "-ApiPort", "8300", "-WebPort", "5500").out;
    assert.match(own, /--port 8300/);
    assert.match(own, /START powershell .*npx vite --host 127\.0\.0\.1 --port 5500/);
    assert.match(own, /START http:\/\/localhost:5500/);
    for (const root of [owner, foreign, named]) {
      const usual = demo(root).out;
      assert.match(usual, /--port 8021/);
      assert.match(usual, /--port 5176/);
    }
  });

test("vite: the guard stops only dev and preview servers of a worker worktree", () => {
  const helper = pathToFileURL(join(repo, "frontend", "workerPorts.mjs")).href;
  const configUrl = (root) => pathToFileURL(join(root, "frontend", "vite.config.ts")).href;
  const start = (root, hook, port, env = {}) => run(process.execPath, ["--input-type=module", "-e", `
    import { workerPortsGuard } from ${JSON.stringify(helper)};
    workerPortsGuard(${JSON.stringify(configUrl(root))}).${hook}({ config: { server: { port: ${port} }, preview: { port: ${port} } } });
    console.log("started");
  `], { env });
  const strict = (root, env) => run(process.execPath, ["--input-type=module", "-e", `
    import { workerPortsGuard } from ${JSON.stringify(helper)};
    console.log(JSON.stringify(workerPortsGuard(${JSON.stringify(configUrl(root))}).config() ?? null));
  `], { env }).out.trim();
  for (const root of [worker, sibling]) {
    assert.deepEqual(JSON.parse(strict(root, {})), { server: { strictPort: true }, preview: { strictPort: true } });
    assert.equal(strict(root, { VITEST: "true" }), "null");
  }
  for (const root of [owner, foreign, named]) assert.equal(strict(root, {}), "null");
  for (const hook of ["configureServer", "configurePreviewServer"]) {
    assertRefusal(start(worker, hook, 5500), "ERP_API_PORT=");
    assertRefusal(start(worker, hook, 5500, { ERP_API_PORT: "8021" }), "ERP_API_PORT=");
    assertRefusal(start(worker, hook, 5176, { ERP_API_PORT: "8300" }), "--port ");
    assert.equal(start(worker, hook, 5500, { ERP_API_PORT: "8300" }).out.trim(), "started");
    assert.equal(start(worker, hook, 5176, { VITEST: "true" }).out.trim(), "started");
    for (const root of [owner, foreign, named]) assert.equal(start(root, hook, 5176).out.trim(), "started");
  }
  const config = readFileSync(join(repo, "frontend", "vite.config.ts"), "utf8");
  assert.ok(config.includes("workerPortsGuard(import.meta.url)"));
});
