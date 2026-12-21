---
name: coordinator-on-fable
description: Owner 08.12.2026 — the coordinator session runs on the strongest model (Fable) on purpose; save limit on the fleet, not on the coordinator
metadata:
  type: feedback
---

Owner 08.12.2026, when the coordinator suggested moving itself from Fable 5.2 to Opus to save the limit: «погоди, логика
как раз была что координатор на фабле будет, он будет координировать, оркестрировать». Do not propose a cheaper model for
the coordinator session.

Screens, same day, when the coordinator proposed Sonnet for screen work: «экраны на сонете… и так криво много где, то
что интерфейсом не удобно пользоваться… если сможешь нормально ему пояснять и проверять, то ок». So: screen work that
needs judgment about what is convenient (a new layout, the order of actions, mockups) stays on Opus; Sonnet gets only
mechanical screen fixes (a wrong label, a raw code, a dead button, an error text, a missing field check) with an exact
brief — what is seen now, what must be seen, which file, which test. Every screen PR: before/after shots at three sizes,
`design-critique`, a reviewer, and the coordinator looks at the after-shot before the merge. If Sonnet's screens come out
worse, move those lanes back to Opus and tell the owner.

**Why:** the coordinator decides what merges, how review findings are judged and how domain disputes are settled — the
calls where a mistake costs most.
**How to apply:** economy comes from the fleet: workers and reviewers on Opus (the `erp-reviewer` card for re-checks),
about 8 agents at a time, one or two reviewers per PR instead of a many-agent scenario, short coordinator turns. The same
day the owner said of ultracode «тебе виднее, мне главное результат» — it stays off unless he turns it on; a
multi-agent scenario for one named task needs only his word for that task. Related: [[owner-working-rules]],
[[parallel-sessions-worktrees]].

**Owner 22.12.2026 (night run), after the coordinator asked his leave to raise worker effort and to run multi-agent
reviews:** «так ты же сам решаешь как агентов запускать, на какой модели и на каком размышлении и давать ли им
ультракод, я думал это в твоей стезе, а то мне кажется что мы не всё используем, много чего упускаем». So the choice of
model, reasoning effort and a multi-agent workflow (`review-pr`, a designed-lane plan, `env-cleanup-audit`) for a task
is the coordinator's own, standing — do not ask. This replaces «ultracode stays off unless he turns it on» above; the
limit arithmetic below still binds (a workflow is spent where a mistake is expensive: data deletion, migrations,
counts of pieces or money, controlled documents — not on wiring and copy).
The same night showed the cost of NOT reloading this note after a context compaction: four screen lanes (two of them
redesigns) went to Sonnet and no `design-critique` ran, against the rule above. **How to apply:** at the start of a
session and after every compaction re-read this note and [[erp-screens-rules]] before dispatching; a redesign lane =
Opus + mockups first + `design-critique` on the after-shots; a dangerous PR = `review-pr` workflow, not one reviewer.

**Measured burn, 10.12.2026 (owner's numbers):** weekly limit 22 % at ~09:50 → 38 % at ~12:45 → 52 % at 15:42 Berlin, i.e. about
5 % of the WEEK per hour with 8–9 agents at once (several on Opus) plus the coordinator answering every notification; the 5-hour
window ran out at ~15:20 and killed six agents mid-work. **How to apply:** with N % left and D days to the reset, the day's budget
is N/D; keep ≤ 3 agents at once, Opus only for stock / status / techcard logic, Sonnet for the rest; no walk batches or polish
lanes when the owner's priority lane (techcards) needs the budget; do not react to every notification with a tool round — batch
them; tell the owner the forecast when the burn rate changes.
