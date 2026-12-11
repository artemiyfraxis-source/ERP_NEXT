---
name: design-renders-first
description: Any design change starts with rendered mockup screens (PNG) for the owner's approval, before any code; never ASCII sketches in chat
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
**Never park on approval (owner 08.12):** the label-editor renders waited 4 days for a «да» nobody chased — «почему ты не
решил, я же сказал решаешь ты». Show the renders, then decide yourself (drop invented features) and build; the owner
corrects after. Waiting is allowed only when he explicitly said «жду моего да» for that item. Related: [[erp-screens-rules]], [[owner-cant-open-artifacts]].
