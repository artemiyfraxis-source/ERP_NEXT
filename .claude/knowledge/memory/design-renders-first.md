---
name: design-renders-first
description: Work order is render → build → compare the built screen with the render; mockup PNGs before any code, never ASCII sketches in chat
metadata:
  type: feedback
---

Owner 04.12.2026: «когда мы меняем дизайн, сначала ты мне делаешь экраны — у тебя как будто мозг включается и ты делаешь
нормальный дизайн». Earlier the same day: «почему ты мне в чате их шлёшь вместо рендеров» (ASCII sketches rejected).

**Why:** mockups drawn as real screens came out much better than designs improvised in code or text; the owner approves
the picture, then the code follows it.
**How to apply:** for a redesign or a new screen: HTML mockup on the ERP tokens (styles.css colours, Open Sans, real
prod data where possible) → Playwright PNGs at 1536 px for every state (empty/ready, working, success, failure, menus) →
LOOK at them, fix → give the owner clickable file links (docs/design/<topic>-<date>/) → implement only after his «да»,
matching the render. Example: docs/design/vna-bench-2026-12-04/ (mockup.html, card.html). Small fixes (a label, a
column) don't need a render.
**Three steps, in this order (owner 11.12.2026, on the techcard sheet: «порядок работы такой: сначала рендер, потом
исполнение, потом сравнение»; «ты смотрел новые тк и сравнивал с тем что ты хотел видеть?»):** 1) render of what the
screen / figure should look like; 2) build; 3) put the built result (real card on prod or a stand) NEXT TO the render and
list the differences — the task is not done until that comparison is made and reported. Applies to figures and sheet
blocks too, not only whole screens: a worker drawing a new figure straight in code and me judging only its after-shot
skips step 1 (that is what happened with the lug and tube figures on 11.12). Checking a card against a defect list is
not the comparison. Briefs for screen work say: render first, compare at the end.
Owner confirmed it the same evening as a standing rule for all work: «это да постоянное правило для работы, а то часто
получается нейрослоп» — the comparison step is what catches generic, plausible-looking output that nobody checked against
the intended picture.
**Never park on approval (owner 08.12):** the label-editor renders waited 4 days for a «да» nobody chased — «почему ты не
решил, я же сказал решаешь ты». Show the renders, then decide yourself (drop invented features) and build; the owner
corrects after. Waiting is allowed only when he explicitly said «жду моего да» for that item. Related: [[erp-screens-rules]], [[owner-cant-open-artifacts]].
