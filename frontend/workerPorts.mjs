// Порты 8021/5176 — локальный просмотр владельца. В рабочей папке исполнителя стенд, скрипт снимков и dev/preview Vite
// без своих портов не стартуют; во всех остальных папках умолчания прежние. Лежит в frontend/, потому что его
// импортирует vite.config.ts, а в образ попадает только эта папка; скрипты scripts/demo берут его отсюда же.
const OWNER_PORTS = [8021, 5176];

export function isWorkerRoot(root, platform = process.platform) {
  let path = root.replaceAll("\\", "/").replace(/\/+$/, "");
  if (platform === "win32") path = path.toLowerCase();
  return path.includes("/.claude/worktrees/") || path.slice(path.lastIndexOf("/") + 1).startsWith("erp-wt-");
}

function refuse(setting) {
  console.error(`Рабочая папка исполнителя: задайте ${setting} — порты по умолчанию 8021/5176 заняты просмотром владельца`);
  process.exit(1);
}

/** Адрес стенда для скрипта: заданный или `fallback`; у исполнителя — только заданный и не на портах владельца. */
export function standUrl(root, value, fallback) {
  if (isWorkerRoot(root) && (!value || OWNER_PORTS.includes(Number(URL.parse(value)?.port)))) {
    refuse("ERP_URL=http://127.0.0.1:<порт из брифа>");
  }
  return value || fallback;
}

/** Только запуск серверов dev и preview: сборка этих хуков не зовёт, vitest отсекается по VITEST. */
export function workerPortsGuard(root, env = process.env) {
  const check = (webPort) => {
    if (env.VITEST || !isWorkerRoot(root)) return;
    if (!env.ERP_API_PORT || OWNER_PORTS.includes(Number(env.ERP_API_PORT))) refuse("ERP_API_PORT=<порт из брифа>");
    if (OWNER_PORTS.includes(webPort)) refuse("--port <порт из брифа>");
  };
  return {
    name: "erp:worker-ports",
    configureServer: (server) => check(server.config.server.port),
    configurePreviewServer: (server) => check(server.config.preview.port),
  };
}
