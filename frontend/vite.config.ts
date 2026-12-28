import { defineConfig, type Plugin } from "vitest/config";
import legacy from "@vitejs/plugin-legacy";
import react from "@vitejs/plugin-react";
import { workerPortsGuard } from "./workerPorts.mjs";

// Экран показывает время цеха (serverTime.ts, Europe/Berlin) на любом ПК, поэтому тесты не зависят от пояса процесса.
// По умолчанию процесс тестов — в поясе цеха; ERP_TEST_TZ проверяет «браузер в другом поясе»:
// `ERP_TEST_TZ=UTC npx vitest run`, `ERP_TEST_TZ=America/New_York npx vitest run` — должно быть так же зелёно.
declare const process: { env: Record<string, string | undefined> };
process.env.TZ = process.env.ERP_TEST_TZ ?? "Europe/Berlin";

/** Vite's injection of a chunk's CSS into a non-ESM bundle, before and after minification. */
const INJECTED_STYLE = /createElement\([`'"]style[`'"]\)[;,]\s*[\w$]+\.textContent\s*=/;
const RESOLVE_CHECK = 'if(!import.meta.resolve)throw Error("import.meta.resolve not supported")';

/** The ERP's CSP is `script-src 'self'`: no inline scripts, no data: modules. @vitejs/plugin-legacy needs both — four
 *  inline loader scripts in index.html and a `data:` module at the top of every modern chunk that throws where
 *  `import.meta.resolve` is missing (Chrome 70 on the ТСД), so that such a browser runs the legacy bundle instead. The
 *  same behaviour without either: the loaders become small files next to the bundle, the data: module becomes the same
 *  check as the chunk's first statement. A plugin update that changes its inline code fails the build here.
 *
 *  The chunks rewritten in `generateBundle` keep the name hashed before the rewrite, so the server does not keep them a
 *  year: backend/app/shared/security_headers.py (`_named_by_content`) names them — today `index-<hash>.js` and
 *  `polyfills-<hash>.js`. A new entry page with another name, or a rewrite of other chunks here, would silently get that
 *  year: keep the two lists together. */
function legacyWithoutInlineScripts(): Plugin {
  const detect = `import.meta.url;import("_").catch(()=>1);(async function*(){})().next();if(import.meta.resolve)window.__vite_is_modern_browser=true`;
  return {
    name: "erp:legacy-without-inline-scripts",
    enforce: "post",
    apply: "build",
    generateBundle(_options, bundle) {
      // `import'data:text/javascript,"<chunk>";<check>';` → `<check>;` (the chunk name only kept the data: URLs unique).
      const head = "import'data:text/javascript,";
      for (const file of Object.values(bundle)) {
        if (file.type !== "chunk" || !file.code.startsWith(head)) continue;
        const end = file.code.indexOf(`${RESOLVE_CHECK}';`);
        const between = end < 0 ? "" : file.code.slice(head.length, end);
        if (end < 0 || !(between === "" || (between.startsWith('"') && between.endsWith('";') && !between.includes("'")))) {
          this.error(`${file.fileName}: незнакомая проверка plugin-legacy — сверить с CSP`);
        }
        file.code = `${RESOLVE_CHECK};${file.code.slice(end + RESOLVE_CHECK.length + 2)}`;
      }
      // Vite вставляет CSS куска SystemJS тегом <style>: CSP его блокирует, и на старом браузере экран без стилей.
      for (const file of Object.values(bundle)) {
        if (file.type === "chunk" && INJECTED_STYLE.test(file.code)) {
          this.error(`${file.fileName}: стиль вставляется тегом <style> (CSP style-src 'self') — нужен build.cssCodeSplit: false`);
        }
      }
      const page = bundle["index.html"];
      if (!page || page.type !== "asset" || typeof page.source !== "string") return;
      const emit = (name: string, source: string) =>
        `/${this.getFileName(this.emitFile({ type: "asset", name, source }))}`;
      const html = page.source.replace(/<script([^>]*)>([^<]+)<\/script>/g, (_tag, attributes: string, code: string) => {
        if (code.startsWith("import'data:text/javascript,") && code.includes("window.__vite_is_modern_browser=true")) {
          return `<script type="module" src="${emit("legacy-detect.js", detect)}"></script>`;
        }
        if (code.startsWith("!function(){if(window.__vite_is_modern_browser)return;")) {
          return `<script type="module" src="${emit("legacy-fallback.js", code)}"></script>`;
        }
        if (code.startsWith('!function(){var e=document,t=e.createElement("script");if(!("noModule"in t)')) {
          return `<script nomodule src="${emit("legacy-safari-nomodule.js", code)}"></script>`;
        }
        if (attributes.includes('id="vite-legacy-entry"') && code.startsWith("System.import(")) {
          return `<script${attributes} src="${emit("legacy-entry.js", code)}"></script>`;
        }
        this.error(`index.html: встроенный скрипт не пройдёт CSP (script-src 'self'): ${code.slice(0, 80)}`);
      });
      page.source = html;
    },
  };
}

export default defineConfig({
  plugins: [
    react(),
    // Рабочая папка исполнителя не занимает порты просмотра владельца (8021/5176).
    workerPortsGuard(import.meta.url),
    // ТСД склада (AUTOID / SEUIC, Android 8.1) — Chrome 70: the default target (2023+ browsers) gave it a white screen in
    // Roller_Buyer. Same settings as there: browsers without import.meta.resolve (Chrome 70 among them) run the legacy
    // SystemJS bundle with polyfills by usage; current browsers keep the modern one.
    legacy({ targets: ["chrome >= 49", "android >= 5"], modernTargets: ["chrome >= 64", "android >= 64"], modernPolyfills: true }),
    legacyWithoutInlineScripts(),
  ],
  // Один файл стилей, его подключает <link> из index.html. Иначе старый бандл (SystemJS) вставляет CSS каждого куска, и
  // входного тоже, тегом <style>, который CSP блокирует. Порядок правил — src/entryStyles.ts.
  // `manifest` — список кусков сборки (`/.vite/manifest.json`): по нему разделы и окна качаются вперёд (downloadChunk.ts).
  build: { cssTarget: "chrome64", cssCodeSplit: false, manifest: true,
    // Меню, «несохранённые правки» и метка статуса нужны первой загрузке. Без подсказки сборщик разносит их по трём
    // файлам (их берут и отложенные окна), и «Сегодня» просит на два файла больше (28.12.2026).
    rolldownOptions: { output: { codeSplitting: { includeDependenciesRecursively: false,
      groups: [{ name: "navigation", test: /[\\/]src[\\/](navigation|EditSection|statusTone)\.tsx?$/ }] } } } },
  server: {
    host: "127.0.0.1",
    port: 5176,
    // СТО из docs/quality показывается в «Методике проверки» ВАЦ (импорт `?raw`): docs — рядом с frontend.
    fs: { allow: [".", "../docs/quality"] },
    proxy: {
      "/api": `http://127.0.0.1:${process.env.ERP_API_PORT ?? "8021"}`,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
    // Bound concurrent jsdom/generator memory and CPU use while keeping per-file isolation.
    pool: "threads",
    maxWorkers: 4,
    // Тяжёлые экраны (сетки на 100+ строк, производство) в полном параллельном прогоне не укладываются в 5 с.
    testTimeout: 15_000,
  },
});
