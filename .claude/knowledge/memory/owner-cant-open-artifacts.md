---
name: owner-cant-open-artifacts
description: "Owner can't open claude.ai artifacts / Claude Docs — deliver documents as Markdown files in the repo (docs/) with a GitHub link"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 128bab83-781a-4ce3-a66d-a0a9a0fa29cb
  modified: 2026-12-07T14:34:12.105Z
---

Owner 23.10.2026: «у меня такое не открывается то что ты делаешь, запиши тоже» — a Claude Doc (claude.ai/artifact/…) did not open for him (his Claude account works only through a proxy from his PC).

**Why:** a link he can't open = no deliverable.
**How to apply:** documents, plans and analyses for the owner go into the repo as Russian Markdown under `docs/<topic>/…md` (merged via a docs PR like any change), and the reply carries the GitHub link (repo is public) plus a 3–5 line summary in chat. Don't use Claude Docs / Artifact pages for him.
Same for design renders (owner 07.12.2026: «я не могу отсюда открыть» about local PNG paths): push the
`docs/design/<topic>/` folder with a README.md embedding the PNGs to its own branch and send the GitHub blob link
of that README — never local file paths. Clickable HTML prototypes: give a raw.githack.com URL pinned to the
commit SHA (`raw.githack.com/<owner>/<repo>/<sha>/<path>`); the branch URL is cached and showed him a stale version (07.12). Related: [[owner-working-rules]].
