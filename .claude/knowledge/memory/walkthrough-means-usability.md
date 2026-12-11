---
name: walkthrough-means-usability
description: "A product walkthrough for the owner must judge usability and layout and propose redesigns, not only list defects"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-09T11:54:41.305Z
---

When the owner asks to walk the product («обход», «везде тыкал»), he expects three things together: every control
pressed and its function checked, a judgement of usability (button placement, number of steps, how a person actually
does the job), and redesign proposals for windows plus one common working principle — with mockups.

Owner, 09.12.2026, after a defects-only walkthrough of 15 blocks: «я просто дизайн расположение кнопок и как всем
пользоватся имел ввиду вообще что бы ты везде тыкал и проверял функционал и предлагал на редизайн окна и принцип».
His word «навигация» in that exchange meant this, not menu/URL defects (my reading of his first message was too narrow).

**Why:** the first walkthrough reported ~330 defects and no layout or flow proposals; he had to ask again.

**How to apply:** a walkthrough brief carries role jobs done end to end with step counts, a per-window pattern
inventory, and proposal mockups (see [[design-renders-first]], [[erp-screens-rules]]); reports for him go as repo
Markdown with demo-data screenshots ([[owner-cant-open-artifacts]]). Brief used on 09.12: `erp-coord-1208\walk\UX-BRIEF.md`
(local, outside the repo).

**Completeness (owner 10.12.2026: «а ты точно тогда все окна обошёл?», «ну тогда и на телефоне надо?»):** the 09.12 walk
missed stage variants of one window (the intake board has three card windows, only one showed the data block), never
compared sibling windows, and looked only at 1366 and tablet. A walk is complete only when: the window list comes from
a census of the CODE (every dialog and its variants by stage/role), sibling windows are compared for the same structure,
and EVERY screen and window, not a chosen subset (owner 10.12: «ну всё и на телефоне»), is looked at on three widths — ≈ 2560 (the owner's monitor), 1366 and a phone (390); tablet 1024 for
shop workplaces; the warehouse ТСД's old browser for its screens. See [[coordinator-looks-at-every-window]].
