// dist/version.json for the server image (Dockerfile, stage web): open tabs poll it and reload once the user is idle
// when the version changes (src/UpdateBanner.tsx) — without it a tab kept the old build and went white on the next
// lazy section after a release (audit SHELL-02, 08.12.2026). Same fields as scripts/update-local.ps1 writes; `news`
// stays empty on the server, so no «Обновлено» banner, only the reload.
//   APP_REVISION=<commit> node scripts/write-version.mjs [dist]
// deploy/update.sh passes the commit from REVISION; a build without it (local docker build, "?" when REVISION is
// missing) gets the build time, so the version still changes from build to build.
import { writeFileSync } from "node:fs";
import { join } from "node:path";

const dist = process.argv[2] ?? "dist";
const now = new Date();
const pad = (value) => String(value).padStart(2, "0");
const day = `${pad(now.getUTCDate())}.${pad(now.getUTCMonth() + 1)}.${now.getUTCFullYear()}`;
const time = `${pad(now.getUTCHours())}:${pad(now.getUTCMinutes())}`;
const given = (process.env.APP_REVISION ?? "").trim();
const version = given && given !== "?"
  ? given
  : `build-${now.getUTCFullYear()}${pad(now.getUTCMonth() + 1)}${pad(now.getUTCDate())}${time.replace(":", "")}${pad(now.getUTCSeconds())}`;

writeFileSync(join(dist, "version.json"), `${JSON.stringify({ version, date: `${day} ${time} UTC`, news: [] }, null, 2)}\n`);
console.log(`version.json: ${version}`);
