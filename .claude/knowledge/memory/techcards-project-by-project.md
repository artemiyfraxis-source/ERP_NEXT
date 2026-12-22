---
name: techcards-project-by-project
description: "Unfinished techcards are done project by project; each pass judges the ETK itself and fixes at the source"
metadata:
  type: project
---

Owner 10.12.2026: «вцелом много техкарт не готово и надо прям по одной идти делать с тобой … идти по каждому проекту через
тебя что бы ты и удобство дотягивал и функции добавлял»; «сам вид ТК тоже надо смотреть»; «картинки в них, текст в них, в
шаблонах».

**Why:** the generator and the ETK document were built feature by feature; real products hit gaps only the owner sees.
**How to apply:**
- Unit of work = one real project: reproduce it on a local stand from prod read-only (customer data never enters the
  repo), build every КБ's ETK in the generator as a technologist, record each stop: unclear / missing function / bug /
  reference data / document view. The next similar product must go through without them. Nearest deadline first.
- Judge the ETK itself every time: screen view, print form, what the fitter sees per operation, pictures (right part, real
  dimensions, readable), operation texts and their templates.
- A remark found on one card is fixed at the source (generator rule, operation template, ETK view), never patched on the
  card (owner: «чтобы в будущем генератор так не делал»). Walk the cards unprompted and report what changed. Ask only what
  the owner alone knows about the product.
Related: [[module-techcards]].
