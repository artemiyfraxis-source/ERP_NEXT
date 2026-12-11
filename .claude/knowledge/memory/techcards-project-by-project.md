---
name: techcards-project-by-project
description: "Unfinished techcards are done project by project through the coordinator; each pass fixes usability, adds functions and judges the ETK itself"
metadata:
  node_type: memory
  type: project
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-10T11:58:33.131Z
---

Owner 10.12.2026: «вцелом много техкарт не готово и надо прям по одной идти делать с тобой … идти по каждому проекту
через тебя что бы ты и удобство дотягивал и функции добавлял»; «сам вид ТК тоже надо смотреть»; «картинки в них,
текст в них, в шаблонах». Named pains: «маркировки не понятно как настроить», «цвета многожильного провода не могу
настроить», the route diagram («маршрут юмл как-то не особо»), «генератор далёк от идеала», «всё разрознено».

State on prod that day (read-only): 282 КБ in open projects, 107 without an ETK, 46 in draft.

**Why:** the generator and the ETK document were built feature by feature; real products hit gaps only the owner sees
when he sits down to make a card.

**How to apply:**
- Unit of work = one real project. Reproduce it on a local stand from prod read-only (my interpretation of «через
  тебя»: tool `erp-coord-1208\tc-work\clone_project.py`, customer data never enters the repo), build every КБ's ETK
  in the generator as a technologist, record each stop: unclear / missing function / bug / reference data / document
  view. Fix lanes follow from the gaps; the next similar product must go through without them.
- The ETK itself is judged every time: screen view, print form, what the fitter sees per operation, pictures (right
  part, real dimensions, readable), operation texts, and the templates they come from (fix once in the template).
- The coordinator looks at the shots himself ([[coordinator-looks-at-every-window]]); questions to the owner are only
  what he alone knows about that product. Order: nearest deadline first.
- Related: [[module-techcards]], [[etk-by-semifinished]], [[walkthrough-means-usability]], [[design-renders-first]].

Owner, 10.12.2026 (after my visual remarks on the ETK of 713К.4 КБ1): «я вообще хочу, чтобы ты проходился по ТК и понимал, что с
ними не так, чтобы в будущем генератор так не делал». So a remark found on one card is never patched on that card: it is
fixed at the source — generator rule, operation template text, ETK view — so every future card comes out right; I walk the
cards myself, unprompted, and report what was wrong and which rule changed. See [[crimp-norm-nearest-plus-10]].
