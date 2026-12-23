// Порты 8021/5176 — локальный просмотр владельца. В рабочей папке исполнителя стенд, скрипт снимков и dev/preview Vite
// без своих портов не стартуют; во всех остальных папках умолчания прежние. Лежит в frontend/, потому что его
// импортирует vite.config.ts, а в образ попадает только эта папка; скрипты scripts/demo берут его отсюда же.
const OWNER_PORTS = [8021, 5176];

export function isWorkerRoot(root, platform = process.platform) {
  let path = root.replaceAll("\\", "/").replace(/\/+$/, "");
  if (platform === "win32") path = path.toLowerCase();
  // Именованные папки .claude/worktrees/<имя> — сессии владельца, не исполнителя.
  return /(\/\.claude\/worktrees\/agent-|\/erp-wt-)[^/]*$/.test(path);
}

/** Корень репозитория по file-URL файла из frontend/ (vite.config.ts отдаёт свой import.meta.url). */
export function rootOfConfig(configUrl) {
  return decodeURIComponent(new URL("..", configUrl).pathname).replace(/^\/([a-z]:)/i, "$1");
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
export function workerPortsGuard(configUrl, env = process.env) {
  const root = rootOfConfig(configUrl);
  const guarded = () => !env.VITEST && isWorkerRoot(root);
  const check = (webPort) => {
    if (!guarded()) return;
    if (!env.ERP_API_PORT || OWNER_PORTS.includes(Number(env.ERP_API_PORT))) refuse("ERP_API_PORT=<порт из брифа>");
    if (OWNER_PORTS.includes(webPort)) refuse("--port <порт из брифа>");
  };
  return {
    name: "erp:worker-ports",
    // Занятый свой порт — ошибка: иначе Vite берёт следующий и из 5175 молча попадает на 5176.
    config: () => (guarded() ? { server: { strictPort: true }, preview: { strictPort: true } } : undefined),
    configureServer: (server) => check(server.config.server.port),
    configurePreviewServer: (server) => check(server.config.preview.port),
  };
}
