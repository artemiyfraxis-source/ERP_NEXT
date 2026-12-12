"""Сколько штук ПФ идёт на изделие по стрелкам схемы (PF-QTY, 12.12.2026): стрелка, которая только несёт ту же деталь
дальше, в счёт не идёт; блок, все стрелки которого «1 на изделие», делится между потребителями одним комплектом;
явное per_unit ≠ 1 и комплекты — как нарисованы."""

from decimal import Decimal

from app.modules.techcards.domain.route_demand import carried_links, demand_links, one_set_blocks

D = Decimal


def _links(*edges) -> list[tuple[str, str, Decimal]]:
    return [(source, target, D(per_unit)) for source, target, *rest in edges for per_unit in [rest[0] if rest else 1]]


def _per_product(links) -> dict[str, Decimal]:
    """Штук ПФ на изделие — сумма по потребителям (`production.domain.unit_factors`) по нормализованным стрелкам."""
    consumers: dict[str, list[tuple[str, Decimal]]] = {}
    keys = set()
    for source, target, per_unit in links:
        consumers.setdefault(source, []).append((target, per_unit))
        keys |= {source, target}
    result: dict[str, Decimal] = {}

    def factor(key: str) -> Decimal:
        if key not in result:
            targets = consumers.get(key, ())
            result[key] = sum((per_unit * factor(target) for target, per_unit in targets), D(0)) if targets else D(1)
        return result[key]

    return {key: factor(key) for key in sorted(keys)}


def _need(links, quantity: int) -> dict[str, int]:
    """Нужное этапа при тираже — тираж × штук на изделие, целые с допуском долей (как задание)."""
    return {key: int((value * quantity).quantize(D("0.0001")).to_integral_value()) for key, value in _per_product(links).items()}


def test_a_branch_going_into_the_splice_and_on_into_the_assembly_is_one_piece_663k2():
    """663К.2 КБ1, задание на 4: pf-A2 → pf-spl1 и транзитная pf-A2 → pf-final — та же ветвь; было 8, нужно 4."""
    drawn = _links(("cut", "pf-A1"), ("cut", "pf-A2"), ("pf-A1", "pf-spl1"), ("pf-A2", "pf-spl1"),
                   ("pf-spl1", "pf-final"), ("pf-A2", "pf-final"))
    assert _need(drawn, 4)["pf-A2"] == 8  # прежний счёт
    links = demand_links(drawn, {"cut"})

    assert ("pf-A2", "pf-final") not in {(source, target) for source, target, _ in links}
    assert _need(links, 4) == {"cut": 4, "pf-A1": 4, "pf-A2": 4, "pf-spl1": 4, "pf-final": 4}
    # Ветвь-источник (без своих входов) стрелку не теряет, но делится одним комплектом: те же 4.
    source = demand_links(_links(("pf-A1", "pf-spl1"), ("pf-A2", "pf-spl1"), ("pf-spl1", "pf-final"),
                                 ("pf-A2", "pf-final")))
    assert {(s, t): p for s, t, p in source if s == "pf-A2"} == {("pf-A2", "pf-spl1"): D("0.5"), ("pf-A2", "pf-final"): D("0.5")}
    assert _need(source, 4)["pf-A2"] == 4


def test_a_splice_feeding_two_branches_is_made_once_per_product_demo_708k2():
    """Демо 708К.2 КБ1: резка и трубки (комплекты) → сросток → X1, X2 → изделие; задание на 40 показывало «18 / 80»."""
    drawn = _links(("cut", "s1"), ("tubes", "s1"), ("s1", "x1"), ("s1", "x2"), ("x1", "final"), ("x2", "final"))
    assert _need(drawn, 40)["s1"] == 80  # прежний счёт
    links = demand_links(drawn, {"cut", "tubes"})

    assert links == _links(("cut", "s1"), ("tubes", "s1"), ("s1", "x1", "0.5"), ("s1", "x2", "0.5"), ("x1", "final"),
                           ("x2", "final"))
    assert set(_need(links, 40).values()) == {40}


def test_marked_wires_split_between_three_connectors_are_one_set_708k5():
    """708К.5 КБ1 (ручная схема): маркированные провода → три разъёма со своими списками проводов; A1 → B1 и
    транзитная A1 → spl1 (через B1)."""
    drawn = _links(("wiremark", "A1"), ("wiremark", "B1"), ("wiremark", "C1"), ("A1", "B1"), ("A1", "spl1"),
                   ("B1", "spl1"), ("C1", "spl1"), ("spl1", "final"))
    assert _need(drawn, 15)["wiremark"] == 60  # прежний счёт: 15 × (2 + 1 + 1)
    links = demand_links(drawn)

    assert ("A1", "spl1") not in {(source, target) for source, target, _ in links}
    shares = [per_unit for source, _, per_unit in links if source == "wiremark"]
    assert len(shares) == 3 and sum(shares, D(0)) == 1
    assert set(_need(links, 15).values()) == {15}
    # Без B1 → spl1 у A1 два потребителя — тоже один комплект: по половине.
    split = demand_links(_links(("wiremark", "A1"), ("wiremark", "B1"), ("wiremark", "C1"), ("A1", "B1"), ("A1", "spl1"),
                                ("B1", "final"), ("C1", "spl1"), ("spl1", "final")))
    assert {(s, t): p for s, t, p in split if s == "A1"} == {("A1", "B1"): D("0.5"), ("A1", "spl1"): D("0.5")}
    assert set(_need(split, 15).values()) == {15}


def test_a_chain_with_two_per_product_stays_as_drawn():
    drawn = _links(("a", "b", 2), ("b", "c"))
    assert demand_links(drawn) == drawn
    assert _need(demand_links(drawn), 15) == {"a": 30, "b": 15, "c": 15}
    # Транзитная стрелка в обход «2 на изделие» — та же деталь a, идущая через b: a — 2 на изделие, не 2 + 1.
    carried = demand_links(_links(("x", "a"), ("a", "b", 2), ("b", "c"), ("a", "c")))
    assert ("a", "c") not in {(source, target) for source, target, _ in carried}
    assert _need(carried, 15)["a"] == 30


def test_a_kit_keeps_its_shares_and_its_arrows():
    drawn = _links(("cut", "c1"), ("cut", "c2"), ("cut", "c3"), ("c1", "fin"), ("c2", "fin"), ("c3", "fin"))
    links = demand_links(drawn, {"cut"})
    assert [per_unit for source, _, per_unit in links if source == "cut"] == [D("0.333334"), D("0.333333"), D("0.333333")]
    assert _need(links, 10)["cut"] == 10
    # Стрелки комплекта не убираются, даже транзитные (у комплекта со входом — тоже).
    fed = _links(("raw", "cut"), ("cut", "c1"), ("c1", "fin"), ("cut", "fin"))
    assert carried_links(fed, {"cut"}) == fed
    # Комплект с неравными потребителями — доли по штукам потребителя (2 и 1 на изделие): Σ доля × штук = 1.
    unequal = demand_links(_links(("cut", "c1"), ("cut", "c2"), ("c1", "fin", 2), ("c2", "fin")), {"cut"})
    assert _per_product(unequal)["cut"].quantize(D("0.0001")) == 1


def test_an_explicit_per_unit_other_than_one_keeps_the_block_as_drawn():
    drawn = _links(("s", "x1", 2), ("s", "x2"), ("x1", "fin"), ("x2", "fin"))
    assert one_set_blocks(drawn) == set()
    assert demand_links(drawn) == drawn
    assert _need(demand_links(drawn), 10)["s"] == 30
    # Транзитная стрелка с явным «2» — не та же деталь: остаётся.
    explicit = _links(("x", "a"), ("a", "b"), ("b", "c"), ("a", "c", 2))
    assert carried_links(explicit) == explicit


def test_a_coax_chain_gives_the_run():
    """Коаксиальная сборка (генератор, 796К.2): кабель → контакт А → контакт В → сторона А (+ трубки) → В → изделие."""
    drawn = _links(("wires", "crimpedA"), ("crimpedA", "crimpedB"), ("crimpedB", "A"), ("tubes", "A"), ("A", "B"),
                   ("B", "final"))
    assert demand_links(drawn) == drawn
    assert set(_need(demand_links(drawn), 15).values()) == {15}
    short = _links(("wires", "A"), ("tubes", "A"), ("A", "final"))
    assert set(_need(demand_links(short, {"wires", "tubes"}), 15).values()) == {15}
    # Трубки «2 на изделие» — как нарисовано.
    assert _need(demand_links(_links(("wires", "A"), ("tubes", "A", 2), ("A", "final"))), 15) == {
        "A": 15, "final": 15, "tubes": 30, "wires": 15}


def test_bad_input_never_loops_and_keeps_every_way():
    cyclic = _links(("r", "a"), ("a", "b"), ("b", "a"), ("a", "c"), ("c", "b"), ("b", "c"), ("c", "c"), ("b", "zz"))
    links = demand_links(cyclic)
    kept = {(source, target) for source, target, _ in links}

    def reach(edges, start):
        seen, stack = {start}, [start]
        while stack:
            for s, t in edges:
                if s == stack[-1] and t not in seen:
                    seen.add(t)
                    stack.append(t)
                    break
            else:
                stack.pop()
        return seen

    every = {(source, target) for source, target, _ in cyclic}
    for start in "rabc":
        assert reach(kept, start) == reach(every, start)
    assert ("c", "c") in kept  # петля — как нарисована
    assert demand_links([]) == [] and demand_links(_links(("a", "b"))) == _links(("a", "b"))
