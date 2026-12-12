"""Сколько штук ПФ идёт на изделие по стрелкам схемы (PF-QTY, 12.12.2026, правило после ревью #1434): из счёта уходит
только стрелка, которая несёт ту же деталь дальше (per_unit 1, блок со входами и не комплект, обход из стрелок «1», та же
позиция); всё остальное — как нарисовано, некомплектный блок с несколькими потребителями суммирует их. Доли комплекта —
вниз, Σ доля × штук ≤ 1."""

from decimal import Decimal

from app.modules.techcards.domain.route_demand import Arrow, Carried, carried_arrows, demand_links, set_shares

D = Decimal


def _arrows(*edges) -> list[Arrow]:
    """(from, to[, per_unit[, item]])."""
    return [Arrow(edge[0], edge[1], D(edge[2]) if len(edge) > 2 else D(1), edge[3] if len(edge) > 3 else "")
            for edge in edges]


def _per_product(links) -> dict[str, Decimal]:
    """Штук ПФ на изделие — точная сумма по потребителям (`production.domain.unit_factors`), без округления."""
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


def _pairs(demand) -> set[tuple[str, str]]:
    return {(source, target) for source, target, _ in demand.links}


BRANCH = "Ветвь X2 «USB.0V», сторона А"


def test_a_branch_carried_into_the_splice_and_on_into_the_assembly_is_one_piece_663k2():
    """663К.2 КБ1: pf-A2 → pf-spl1 и pf-A2 → pf-final с позицией «сама ветвь» — та же деталь; было 2 на изделие."""
    arrows = _arrows(("cut", "pf-A1", 1, "провод 1"), ("cut", "pf-A2", 1, "провод 2"), ("pf-A1", "pf-final"),
                     ("pf-A2", "pf-spl1", 1, BRANCH), ("pf-spl1", "pf-final"), ("pf-A2", "pf-final", 1, f"  {BRANCH.upper()} "))
    demand = demand_links(arrows, {"cut"}, {"pf-A2": BRANCH})

    assert demand.carried == (Carried("pf-A2", "pf-spl1", "pf-final", f"  {BRANCH.upper()} "),)
    assert ("pf-A2", "pf-final") not in _pairs(demand)
    assert set(_per_product(demand.links).values()) == {1}
    assert demand.summed == ()


def test_an_arrow_without_an_item_is_carried_along_coax_708k():
    """708К. КБ11 (генератор, без позиций): A → crimpedB → B и A → B — сторона А идёт через обжим В."""
    demand = demand_links(_arrows(("wires", "A"), ("tubes", "A"), ("A", "crimpedB"), ("A", "B"), ("crimpedB", "B"),
                                  ("B", "final")))
    assert demand.carried == (Carried("A", "crimpedB", "B"),)
    assert set(_per_product(demand.links).values()) == {1}


def test_an_item_equal_to_the_first_bypass_arrow_is_the_same_piece():
    demand = demand_links(_arrows(("in", "u"), ("u", "w", 1, "жгут"), ("w", "v"), ("u", "v", 1, "Жгут")), names={"u": "Узел"})
    assert ("u", "v") not in _pairs(demand)
    kept = demand_links(_arrows(("in", "u"), ("u", "w", 1, "жгут"), ("w", "v"), ("u", "v", 1, "провод")), names={"u": "Узел"})
    assert ("u", "v") in _pairs(kept) and kept.carried == ()


def test_marked_wires_with_different_lists_per_connector_are_never_dropped_708k5():
    """708К.5 КБ1: маркированные провода → три разъёма со своими списками; A1 → B1 и A1 → spl1 — сам разъём A1."""
    names = {"pf-wiremark": "Провода с маркировкой", "pf-A1": "Разъём X1 собран"}
    arrows = _arrows(("pf-cut", "pf-wiremark", 1, "провода"), ("pf-wiremark", "pf-A1", 1, "красный 2, чёрный 8"),
                     ("pf-wiremark", "pf-A2", 1, "красный 1, чёрный 1"), ("pf-wiremark", "pf-B1", 1, "красный 1"),
                     ("pf-A1", "pf-B1", 1, "Разъём X1 собран"), ("pf-A1", "pf-spl1", 1, "Разъём X1 собран"),
                     ("pf-A2", "pf-spl1"), ("pf-B1", "pf-spl1"), ("pf-spl1", "pf-final"))
    demand = demand_links(arrows, {"pf-cut"}, names)

    assert demand.carried == (Carried("pf-A1", "pf-B1", "pf-spl1", "Разъём X1 собран"),)
    assert ("pf-wiremark", "pf-B1") in _pairs(demand)
    factors = _per_product(demand.links)
    # Провода — по комплекту на каждый разъём (сумма, как сегодня), но разъём A1 — один (было 2 → провода 4).
    assert (factors["pf-wiremark"], factors["pf-A1"]) == (3, 1)
    assert demand.summed == (("pf-wiremark", 3),)


def test_a_splice_feeding_two_branches_still_sums_and_is_named_demo_708k2():
    demand = demand_links(_arrows(("cut", "s1"), ("tubes", "s1"), ("s1", "x1"), ("s1", "x2"), ("x1", "final"),
                                  ("x2", "final")), {"cut", "tubes"})
    assert demand.carried == () and demand.summed == (("s1", 2),)
    assert _per_product(demand.links)["s1"] == 2
    assert [per_unit for source, _, per_unit in demand.links if source == "cut"] == [D("0.5")]


def test_a_bypass_through_a_two_per_product_arrow_drops_nothing():
    arrows = _arrows(("x", "a"), ("a", "b", 2), ("b", "c"), ("a", "c"))
    demand = demand_links(arrows)
    assert demand.carried == () and list(demand.links) == [(a.source, a.target, a.per_unit) for a in arrows]
    assert _per_product(demand.links)["a"] == 3
    # Само «2 на изделие» в обход не уходит.
    explicit = _arrows(("x", "a"), ("a", "b"), ("b", "c"), ("a", "c", 2))
    assert carried_arrows(explicit) == (explicit, [])


def test_a_source_block_and_a_kit_keep_their_arrows():
    source = _arrows(("a", "b"), ("b", "c"), ("a", "c"))
    assert demand_links(source).carried == ()
    fed_kit = _arrows(("raw", "cut"), ("cut", "c1"), ("c1", "fin"), ("cut", "fin"))
    assert demand_links(fed_kit, {"cut"}).carried == ()


def test_kit_shares_are_unchanged_for_equal_consumers():
    demand = demand_links(_arrows(("cut", "c1"), ("cut", "c2"), ("cut", "c3"), ("c1", "fin"), ("c2", "fin"), ("c3", "fin")),
                          {"cut"})
    assert [per_unit for source, _, per_unit in demand.links if source == "cut"] == [D("0.333334"), D("0.333333"), D("0.333333")]
    assert _per_product(demand.links)["cut"] == 1
    assert demand.summed == ()


def test_kit_shares_round_down_so_the_last_consumer_always_finds_enough():
    """s → x1, x2, x3 → y →2 изделие: точная доля 1/6. Вверх (0,166667) три потребителя брали бы 10,00002 из 10."""
    links = set_shares([("s", "x1", D(1)), ("s", "x2", D(1)), ("s", "x3", D(1)), ("x1", "y", D(1)), ("x2", "y", D(1)),
                        ("x3", "y", D(1)), ("y", "final", D(2))], {"s"})
    shares = [per_unit for source, _, per_unit in links if source == "s"]
    assert shares == [D("0.166666")] * 3
    assert _per_product(links)["s"] == D("0.999996") <= 1
    # Неравные потребители (2 и 1 на изделие): 1/3 вниз — тоже не больше одного комплекта.
    unequal = set_shares([("cut", "c1", D(1)), ("cut", "c2", D(1)), ("c1", "fin", D(2)), ("c2", "fin", D(1))], {"cut"})
    assert _per_product(unequal)["cut"] == D("0.999999")


def test_a_coax_chain_gives_the_run():
    """Коаксиальная сборка (генератор, 796К.2): кабель → контакт А → контакт В → сторона А (+ трубки ×2) → В → изделие."""
    arrows = _arrows(("wires", "crimpedA"), ("crimpedA", "crimpedB"), ("crimpedB", "A"), ("tubes", "A", 2), ("A", "B"),
                     ("B", "final"))
    demand = demand_links(arrows)
    assert demand.carried == () and demand.summed == ()
    assert _per_product(demand.links) == {"A": 1, "B": 1, "crimpedA": 1, "crimpedB": 1, "final": 1, "tubes": 2, "wires": 1}


def test_bad_input_never_loops_and_keeps_every_way():
    cyclic = _arrows(("r", "a"), ("a", "b"), ("b", "a"), ("a", "c"), ("c", "b"), ("b", "c"), ("c", "c"), ("b", "zz"))
    demand = demand_links(cyclic)
    kept = _pairs(demand)

    def reach(edges, start):
        seen, stack = {start}, [start]
        while stack:
            key = stack.pop()
            for s, t in edges:
                if s == key and t not in seen:
                    seen.add(t)
                    stack.append(t)
        return seen

    every = {(arrow.source, arrow.target) for arrow in cyclic}
    for start in "rabc":
        assert reach(kept, start) == reach(every, start)
    assert ("c", "c") in kept  # петля — как нарисована
    assert demand_links([]).links == () and demand_links(_arrows(("a", "b"))).links == (("a", "b", D(1)),)
