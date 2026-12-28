/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** `true` в старом бандле (@vitejs/plugin-legacy) — подставляет сборка. */
  readonly LEGACY?: boolean;
}
