---
name: google-wiring
description: "Google calc access and project Drive documentation; ERP data stays in SQL"
metadata:
  type: project
---

- ERP operational records live in PostgreSQL. Project КД remains in the project's Google Drive folder (owner 25.10), not the ERP DB → [[module-techcards]]. Never write to live legacy warehouse sheets.
- Calc-sheet reading uses a dedicated reader service account in our GCP project (names: brain [[erp-next-infra]]); another similarly named account is not ours.
- КД root «!Проекты» is a folder in the owner's Drive (folder id: brain [[erp-next-infra]]).
- Credentials stay outside git. Check service-account access with Actions `google-access` or `python -m app.modules.requests.google_check`; project-folder OAuth access is a separate concern.
Related: [[module-projects]], [[erp-server]]. Hub: [[erp-next-hub]].
