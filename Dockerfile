# Fraxis ERP Next — one image for the API, the outbox worker and the one-off CLIs (migrations, imports).
# Build context is the repo root; see deploy/README.md.

# Base images by digest, Python packages by hash: deploy/README.md «Образы и пакеты» — how to move them.
FROM node:22-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS web
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
# Lockfile-only layer: cached while package*.json is unchanged. The npm cache mount (BuildKit) survives failed builds,
# and fetch retries ride out a flaky network (a one-off `npm ci` exit 146 on the server, 06.10).
RUN --mount=type=cache,target=/root/.npm     npm config set fetch-retries 5 && npm config set fetch-retry-mintimeout 20000 && npm config set fetch-retry-maxtimeout 120000     && npm ci --no-audit --no-fund
COPY frontend/ ./
# Backend data the frontend imports (harness library seed, ETK marking catalog); tsc -b type-checks the tests that
# import them. test/architecture.test.mjs fails when a new import is not copied here.
COPY backend/data/harness-library/ /src/backend/data/harness-library/
COPY backend/data/etk-marking.json /src/backend/data/etk-marking.json
COPY backend/data/techcard-library-erp.json /src/backend/data/techcard-library-erp.json
COPY backend/tests/techcards/harness_generated_sample.json /src/backend/tests/techcards/harness_generated_sample.json
COPY backend/tests/techcards/harness_generated_tails_sample.json /src/backend/tests/techcards/harness_generated_tails_sample.json
COPY backend/tests/techcards/generator_713k4_config.json /src/backend/tests/techcards/generator_713k4_config.json
# Общие случаи правила марки провода (wireMarks.test.ts читает их вместе с pytest).
COPY backend/tests/techcards/fixtures/wire-mark-cases.json /src/backend/tests/techcards/fixtures/wire-mark-cases.json
# СТО ФРАК-002-2026 — «Полный текст СТО» в «Методике проверки» ВАЦ (VnaMethod.tsx, импорт ?raw).
COPY docs/quality/СТО-ФРАК-002-2026-методика-КСВН.md /src/docs/quality/СТО-ФРАК-002-2026-методика-КСВН.md
COPY docs/quality/СТО-ФРАК-001-2026-типовые-дефекты.md /src/docs/quality/СТО-ФРАК-001-2026-типовые-дефекты.md
COPY docs/quality/СТО-ФРАК-003-2026-коаксиальные-сборки.md /src/docs/quality/СТО-ФРАК-003-2026-коаксиальные-сборки.md
COPY docs/quality/pdf/ /src/docs/quality/pdf/
# Cap the V8 heap so the tsc/vite build stays predictable on a small host instead of being OOM-killed.
ENV NODE_OPTIONS=--max-old-space-size=6144
RUN npm run build && npm run build:tcgen
# /version.json — open tabs reload onto a new build when it changes (frontend/scripts/write-version.mjs). deploy/update.sh
# passes the commit; without it the build time stands in. Declared after the site build: a new commit re-runs only this.
ARG APP_REVISION=
RUN node scripts/write-version.mjs dist

FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 TZ=Europe/Moscow
WORKDIR /app/backend
# Node.js runs the techcard generator form without a browser (app.workflows.techcards_all generate).
# tesseract (rus+eng) + poppler's pdftoppm: OCR of a paper УПД from the warehouse scanner (warehouse/receipt_ocr.py).
RUN apt-get update && apt-get install -y --no-install-recommends nodejs tesseract-ocr tesseract-ocr-rus poppler-utils \
    && rm -rf /var/lib/apt/lists/*
COPY deploy/requirements.hashed.txt /tmp/requirements.hashed.txt
RUN pip install --require-hashes -r /tmp/requirements.hashed.txt && rm /tmp/requirements.hashed.txt
COPY backend/ ./
COPY scripts/ /app/scripts/
# The Windows scan/print agent: the server hands out install.ps1 / agent.ps1 and tells old agents to update.
COPY tools/print-agent/agent.ps1 tools/print-agent/install.ps1 /app/tools/print-agent/
COPY --from=web /src/frontend/dist /app/frontend/dist
COPY --from=web /src/frontend/dist-tools /app/frontend/dist-tools
# The code, the site and the agent files stay root's; the process owns only its data folder.
RUN useradd --system --uid 10001 erp && mkdir -p /app/data/import && chown -R erp /app/data
USER erp
EXPOSE 8000
# main.py serves /app/frontend/dist itself (parents[2] of app/main.py), so one process covers site + API.
# The entrypoint starts uvicorn only when the database is at this image's migration head (or ERP_AUTO_MIGRATE=1 on a
# first install); migrations on a live server go through deploy/update.sh (backup → rehearsal → check).
CMD ["sh", "/app/backend/docker-entrypoint.sh"]
