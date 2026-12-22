---
name: owner-cant-open-artifacts
description: "Owner can't open claude.ai artifacts / Claude Docs — deliver documents as Markdown in the repo with a GitHub link"
metadata:
  type: feedback
---

Owner 23.10.2026: «у меня такое не открывается то что ты делаешь, запиши тоже» — a Claude Doc did not open for him (his
Claude account works only through a proxy from his PC).

**Why:** a link he can't open = no deliverable.
**How to apply:** documents, plans and analyses go into the repo as Russian Markdown under `docs/<topic>/…md` (merged via a
docs PR), and the reply carries the GitHub link plus a 3–5 line summary. No Claude Docs or Artifact pages.
Same for design renders (owner 07.12: «я не могу отсюда открыть» about local paths): push `docs/design/<topic>/` with a
README.md embedding the PNGs and send the GitHub blob link of that README. Clickable HTML prototypes: a raw.githack.com URL
pinned to the commit SHA (the branch URL is cached and showed a stale version). Related: [[owner-working-rules]].
