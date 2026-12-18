"""Правила приведения данных доставки к нормальному виду — только по правилам, без внешних сервисов (данные заказчиков
не покидают сервер). Ничего не придумывают: меняют вид (пробелы, сокращения, кавычки, порядок индекса), но не состав.
Сомнительное не правят, а помечают «проверить вручную» (`Fix.manual`)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_SPACE = re.compile(r"[\s   ]+")
_QUOTE_CHARS = "\"“”„‟«»"
_ANY_QUOTE = re.compile("[" + _QUOTE_CHARS + "]")


@dataclass(frozen=True)
class Fix:
    """`text` — результат правил; `rules` — какие сработали; `manual` — менять автоматически нельзя, `reason` — почему."""

    text: str
    rules: tuple[str, ...] = ()
    manual: bool = False
    reason: str = ""


def _squash(text: object) -> str:
    return _SPACE.sub(" ", str(text or "")).strip()


# ---------------------------------------------------------------- адрес

_B = r"(?<![\w.\-])"
# (правило, формы, сокращение, нужна ли цифра следом)
_ABBREVIATIONS: tuple[tuple[str, str, str, bool], ...] = (
    ("г.", "город|гор|г", "г.", False),
    ("ул.", "улица|ул", "ул.", False),
    ("обл.", "область|обл", "обл.", False),
    ("пр-кт", "проспект|просп|пр-кт|пр-т|пркт", "пр-кт", False),
    ("пер.", "переулок|пер", "пер.", False),
    ("ш.", "шоссе|ш", "ш.", False),
    ("б-р", "бульвар|бул|б-р", "б-р", False),
    ("наб.", "набережная|наб", "наб.", False),
    ("пл.", "площадь|пл", "пл.", False),
    ("мкр.", "микрорайон|мкр|мкр-н", "мкр.", False),
    ("р-н", "район|р-н|р-он", "р-н", False),
    ("пос.", "поселок|посёлок|пос", "пос.", False),
    ("д.", "дом|д", "д.", True),
    ("корп.", "корпус|корп", "корп.", True),
    ("стр.", "строение|стр", "стр.", True),
    ("оф.", "офис|оф", "оф.", True),
    ("пом.", "помещение|пом", "пом.", True),
    ("кв.", "квартира|кв", "кв.", True),
)
_COMPILED = []
for _rule, _forms, _short, _digit in _ABBREVIATIONS:
    if _digit:
        _pattern = re.compile(_B + r"(?i:" + _forms + r")(?:\.\s*|\s+|)(?=\d)")
    elif _short == "г.":
        # «г Москва», «город Москва», «г.Москва»: только перед названием с заглавной буквы.
        _pattern = re.compile(_B + r"(?i:" + _forms + r")(?:\.\s*|\s+)(?=[А-ЯЁA-Z«\"])")
    else:
        _pattern = re.compile(_B + r"(?i:" + _forms + r")(?:\.\s*|\s+|(?=,)|$)")
    _COMPILED.append((_rule, _pattern, _short))

# Обозначения улицы (длинные и короткие формы): два в одном адресе («ул Аминьевское шоссе») — что из них название, неясно.
_STREET_TYPES = re.compile(r"(?<![\w.\-])(?i:улица|ул|проспект|просп|пр-кт|пр-т|переулок|пер|шоссе|ш|набережная|наб|площадь|пл|бульвар|б-р|проезд|тупик|аллея)(?![\w\-])")
# Слова, с которых адрес может начинаться со строчной буквы; иное слово со строчной — адрес обрезан посреди слова.
_LEADING_WORDS = frozenset((
    "г", "город", "гор", "ул", "улица", "д", "дом", "обл", "область", "пр-кт", "просп", "проспект", "пр-т", "пер", "переулок",
    "ш", "шоссе", "наб", "набережная", "пл", "площадь", "мкр", "микрорайон", "р-н", "район", "пос", "поселок", "посёлок",
    "п", "с", "кв", "оф", "стр", "корп", "респ", "республика", "край", "б-р", "бульвар", "проезд", "тупик", "аллея", "рп", "дер", "ст",
))
_INDEX = re.compile(r"(?<![\d\w])\d{6}(?![\d\w])")
_MARKERS = re.compile(r"(?i)(?:\bтел\b|\btel\b|@|\+7|\b8\s?\(?\d{3}|\bинн\b|\bдоб\b)")
_PICKUP = re.compile(r"(?i)(?<![\wа-яё])(?:само\s?вывоз|сами\s+(?:приедут|заберут|заедут|забирают)|(?:приедут|заберут|заедут)\s+сами|заберём\s+сами)")
_PREFIX = re.compile(r"(?i)^(?:г|обл|город|область|респ|республика|край|р-н|пос)\.?\s+")


def _abbreviate(text: str) -> tuple[str, list[str]]:
    used: list[str] = []
    for rule, pattern, short in _COMPILED:
        updated = pattern.sub(short + " ", text)
        if updated != text:
            used.append(f"сокращение {rule}")
            text = updated
    return text, used


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-zа-я0-9]+", text.casefold().replace("ё", "е")))


def _geo_key(part: str) -> str:
    stripped = _PREFIX.sub("", part.strip())
    stripped = re.sub(r"(?i)\s+(?:обл|область|район|р-н)\.?$", "", stripped)
    return stripped.casefold().replace("ё", "е")


def normalize_address(text: object) -> Fix:
    """Адрес доставки: пробелы и запятые, стандартные сокращения (г., ул., д., корп., стр., обл. …), индекс вперёд,
    повторы города/региона убраны. Состав слов не меняется — иначе правка не «уверенная» и уходит на ручную проверку."""
    original = str(text or "")
    if _PICKUP.search(original):
        return Fix(_squash(original), (), True, "самовывоз — не адрес")
    rules: list[str] = ["пробелы"] if original.strip() != _squash(original) and not re.search(r"[;\r\n]", original) else []
    value = _squash(re.sub(r"[;\r\n]+", ", ", original))
    value, used = _abbreviate(value)
    rules += used
    reference = value  # слова после сокращений — с ним сверяется результат
    value = re.sub(r"\s+,", ",", value)
    value = re.sub(r",(?=[^\s\d])|(?<!\d),(?=\d)", ", ", value)
    value = re.sub(r"(?:,\s*){2,}", ", ", value)
    value = _squash(value).strip(" ,;")
    if value != _squash(original):
        rules.append("пробелы и запятые")
    reason = ""
    indexes = _INDEX.findall(value)
    if len(indexes) > 1:
        reason = "в адресе несколько шестизначных чисел — какое из них индекс, неясно"
    elif len(indexes) == 1:
        index = indexes[0]
        without = re.sub(r"\s*,?\s*" + index + r"\s*,?\s*", ", ", value, count=1).strip(" ,")
        moved = f"{index}, {without}" if without else index
        if moved != value:
            value = moved
            rules.append("индекс вперёд")
    kept: list[str] = []
    seen: dict[str, int] = {}
    for part in (p.strip() for p in value.split(",")):
        if not part:
            continue
        key = _geo_key(part)
        if len(key) >= 3 and not any(ch.isdigit() for ch in key):
            if key in seen:
                if _PREFIX.match(part) and not _PREFIX.match(kept[seen[key]]):
                    kept[seen[key]] = part
                rules.append("повтор города/региона убран")
                continue
            seen[key] = len(kept)
        kept.append(part)
    value = ", ".join(kept)
    if _MARKERS.search(original):
        reason = reason or "в адресе есть телефон, ИНН или иные посторонние сведения"
    if len(_STREET_TYPES.findall(original)) >= 2:
        reason = reason or "в адресе два обозначения улицы (ул, шоссе, проспект…): что из них название, неясно"
    first = re.search(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\-]*", re.sub(r"(?<!\d)\d{6}(?!\d)", " ", original))
    if first and first.group(0)[0].islower() and first.group(0).casefold().strip("-") not in _LEADING_WORDS:
        looks_structured = bool(re.search(r"\d|,", value))
        reason = reason or ("адрес начинается с середины слова — похоже, обрезан" if looks_structured else "не похоже на адрес")
    if value and not re.search(r"[A-Za-zА-Яа-яЁё]", value):
        reason = reason or "в адресе нет букв"
    if value and len(value) < 6:
        reason = reason or "слишком короткий адрес"
    if not reason and _words(value) != _words(reference):
        reason = "после правки изменился состав слов"
    rules = list(dict.fromkeys(rules))
    return Fix(value, tuple(rules), bool(reason), reason)


# ---------------------------------------------------------------- организация

_ORG_FORMS = re.compile(r"(?i)^(ооо|оао|зао|пао|ао|ип|нпк|нтц|фгуп|ано|нпо|нпп)(?=[«\"“„])")


def fix_quotes(text: object) -> Fix:
    """Кавычки названия: «ООО "НТЦ "Альбатрос""» → ООО «НТЦ „Альбатрос“». Несбалансированные — на ручную проверку."""
    original = _squash(text)
    source = _ANY_QUOTE.sub('"', original)
    out: list[str] = []
    depth = 0
    for i, ch in enumerate(source):
        if ch != '"':
            out.append(ch)
            continue
        prev = source[i - 1] if i else ""
        nxt = source[i + 1] if i + 1 < len(source) else ""
        after_open = bool(out) and out[-1] in ("«", "„")
        if depth == 0:
            opening = bool(nxt.strip())
        else:
            opening = (not prev or prev.isspace() or prev == "(" or after_open) and bool(nxt.strip())
        if opening:
            if depth == 0 and prev and not prev.isspace() and prev.isalnum():
                out.append(" ")
            out.append("«" if depth % 2 == 0 else "„")
            depth += 1
        else:
            if depth == 0:
                return Fix(original, (), True, "кавычки не сходятся")
            depth -= 1
            out.append("»" if depth % 2 == 0 else "“")
    if depth != 0:
        return Fix(original, (), True, "кавычки не сходятся")
    result = re.sub(r"([«„])\s+", r"\1", "".join(out))
    result = _squash(re.sub(r"\s+([»“])", r"\1", result))
    return Fix(result, ("кавычки",) if result != original else ())


_ORG_ANYWHERE = re.compile(r"(?i)(?<![\wа-яё])(?:ооо|оао|зао|пао|ао|ип|нпк|нтц|фгуп|ано|нпо|нпп)(?![\wа-яё])")


def normalize_company(text: object) -> Fix:
    """Организация: пробелы, кавычки, «ООО»/«АО» отдельным словом перед названием."""
    original = str(text or "")
    squashed = _squash(original)
    rules: list[str] = ["пробелы"] if squashed != original else []
    if not squashed:
        return Fix(squashed, tuple(rules))
    quoted = fix_quotes(squashed)
    if quoted.manual:
        return Fix(squashed, tuple(rules), True, quoted.reason)
    value = quoted.text
    after = re.split(r"[»“]", value)[-1].strip() if re.search(r"[»“]", value) else ""
    before = _ORG_ANYWHERE.search(value)
    if after or (before and before.start() > 0):
        return Fix(value, tuple(rules), True, "в поле организации вместе с названием ещё чьё-то имя или текст")
    if value != squashed:
        rules.append("кавычки")
    spaced = _ORG_FORMS.sub(lambda m: m.group(1) + " ", value)
    if spaced != value:
        rules.append("пробел после формы собственности")
        value = spaced
    strip = re.compile(r"[\s" + _QUOTE_CHARS + "]")
    if strip.sub("", value).casefold() != strip.sub("", squashed).casefold():
        return Fix(value, tuple(rules), True, "после правки изменился состав символов")
    return Fix(value, tuple(rules))


# ---------------------------------------------------------------- получатель, телефон, ТК

def normalize_person(text: object) -> Fix:
    """Получатель: пробелы; регистр — только у значения из 2–3 кириллических слов имени (Фамилия Имя Отчество, с инициалами).
    Одно слово («самовывоз»), название организации и всё в кавычках не перерегистрируются; организация в поле — на ручную проверку."""
    original = str(text or "")
    value = _squash(original)
    rules = ["пробелы"] if value != original else []
    if _ANY_QUOTE.search(value) or _ORG_ANYWHERE.search(value):
        # Одно лишь название организации в поле получателя просто не трогаем; организация вперемешку с именем — на ручную проверку.
        rest = _ORG_ANYWHERE.sub("", re.sub(r"[\"“„‟«].*[\"”»“]", "", value))
        if re.search(r"[A-Za-zА-Яа-яЁё]", rest):
            return Fix(value, tuple(rules), True, "в поле получателя вместе с названием организации ещё чьё-то имя или текст")
        return Fix(value, tuple(rules))
    words = value.split(" ") if value else []
    word = r"[А-ЯЁа-яё]+(?:-[А-ЯЁа-яё]+)*"
    initial = r"[А-ЯЁа-яё]\.?(?:[А-ЯЁа-яё]\.)?"
    looks_like_name = 2 <= len(words) <= 3 and all(re.fullmatch(word, w) or re.fullmatch(initial, w) for w in words) \
        and any(re.fullmatch(word, w) and len(w) > 1 for w in words)
    letters = re.sub(r"[^А-Яа-яЁё]", "", value)
    if looks_like_name and letters and (letters.islower() or letters.isupper()):
        def title(w: str) -> str:
            if re.fullmatch(initial, w):
                return w.upper()
            return "-".join(part[:1].upper() + part[1:].lower() for part in w.split("-"))
        retitled = " ".join(title(w) for w in words)
        if retitled != value:
            value = retitled
            rules.append("регистр ФИО")
    return Fix(value, tuple(rules))


def normalize_contact(text: object) -> Fix:
    """Контакт при записи: как `normalize_person`, плюс одно слово маленькими буквами — имя («николай» → «Николай»).
    Получатель-организация сюда не попадает: у неё одно слово — не имя."""
    fix = normalize_person(text)
    word = fix.text
    if not fix.manual and re.fullmatch(r"[а-яё]+(?:-[а-яё]+)*", word):
        titled = "-".join(part[:1].upper() + part[1:] for part in word.split("-"))
        return Fix(titled, (*fix.rules, "регистр ФИО"))
    return fix


def normalize_phone(text: object) -> Fix:
    """«+7 XXX XXX-XX-XX», когда это явно российский номер; иначе как есть (с пометкой, если цифры есть, а номер не разобран)."""
    original = str(text or "")
    value = _squash(original)
    if not value:
        return Fix(value, ("пробелы",) if value != original else ())
    digits = re.sub(r"\D", "", value)
    if re.sub(r"[\d\s()+\-.]", "", value):
        return Fix(value, (), True, "в телефоне есть текст") if len(digits) >= 7 else Fix(value)
    if value.count("+") > 1 or ("+" in value and not value.startswith("+")):
        return Fix(value, (), True, "несколько номеров или «+» в середине")
    if len(digits) == 11 and digits[0] in "78":
        national = digits[1:]
    elif len(digits) == 10:  # владелец 02.12.2026: «везде можно через +7 вводить» — 10 цифр без кода страны тоже российский номер
        national = digits
    else:
        return Fix(value, (), True, "не похоже на российский номер из 10–11 цифр") if len(digits) >= 7 else Fix(value)
    formatted = f"+7 {national[:3]} {national[3:6]}-{national[6:8]}-{national[8:]}"
    return Fix(formatted, ("телефон +7 XXX XXX-XX-XX",) if formatted != original else ())


CARRIER_ALIASES = {
    "СДЭК": ("сдэк", "сдек", "cdek", "sdek", "сдэк экспресс", "cdek express"),
    "Деловые линии": ("деловые линии", "деловыелинии", "дл", "dellin", "деловые"),
    "ПЭК": ("пэк", "пек", "pecom"),
    "Яндекс Доставка": ("яндекс доставка", "яндекс.доставка", "яндексдоставка", "yandex delivery"),
    "Самовывоз": ("самовывоз", "само вывоз"),
    "Почта России": ("почта россии", "почта рф", "россия почта"),
}
_CARRIER_LOOKUP = {alias: name for name, aliases in CARRIER_ALIASES.items() for alias in aliases}


def normalize_carrier(text: object) -> Fix:
    """ТК по списку: сдек / cdek / СДЭК → «СДЭК». Неизвестное остаётся как есть."""
    original = str(text or "")
    value = _squash(original)
    key = _squash(re.sub(r"[\"«»'“”]+", " ", value)).casefold().replace("ё", "е").strip(" .")
    name = _CARRIER_LOOKUP.get(key)
    if name is None:
        return Fix(value, ("пробелы",) if value != original else ())
    return Fix(name, ("ТК по списку",) if name != original else ())


FIELD_RULES = {
    "receiver": normalize_company, "shipping_point": normalize_address, "customer_address": normalize_address,
    "contact": normalize_person, "phone": normalize_phone, "carrier": normalize_carrier,
}
