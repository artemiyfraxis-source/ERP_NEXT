"""Количество строки УПД против её же арифметики: по форме всего документа, с запасом на округление цены."""

from __future__ import annotations

import pytest

from app.shared.doc_reader.quantities import CHECK_QUANTITY, CHECK_UNREAD, RowMoney, check_rows


def row(quantity, price, net, gross=None, rate="20") -> RowMoney:
    return RowMoney(quantity, price, net, gross, rate)


def texts(*rows: RowMoney, **options) -> list[str]:
    return [check.text for check in check_rows(rows, **options)]


NET = [row(10, 100, 1000, 1200), row(3, 50, 150, 180)]


def test_a_misreading_that_equals_the_sum_with_vat_is_no_form_of_the_document():
    # 100 × 10 = 1000, with 5 % of VAT 1050: read as 105 it gives exactly the sum with VAT.
    misread = row(105, 10, 1000, 1050, "5")
    assert texts(*NET, misread) == ["", "", CHECK_QUANTITY]
    assert texts(misread) == [CHECK_QUANTITY], "nothing else in the document says that its prices carry VAT"


def test_a_document_whose_prices_or_sums_carry_vat_is_right_as_a_whole_and_a_stranger_in_it_is_not():
    with_vat = [row(10, 120, 1000, 1200), row(3, 60, 150, 180), row(7, 12, 70, 84)]
    assert texts(*with_vat) == ["", "", ""]
    assert texts(*with_vat, row(9, 12, 70, 84)) == ["", "", "", CHECK_QUANTITY]
    assert texts(row(10, 100, 1200, None), row(3, 50, 180, None)) == ["", ""], "the only sum column is the one with VAT"
    assert texts(row(10, 100, None, 1200), row(4, 50, None, 180)) == ["", CHECK_QUANTITY]


def test_one_discount_on_several_rows_is_a_form_and_a_lost_comma_never_is():
    discounted = [row(10, 100, 950), row(4, 50, 190), row(7, 20, 133)]
    assert texts(*discounted) == ["", "", ""]
    assert texts(*discounted[:2]) == [CHECK_QUANTITY] * 2
    assert texts(*discounted, row(9, 20, 133)) == ["", "", "", CHECK_QUANTITY]
    # Rounded in the seller's own way: ten rows of a document 0,3 % off, all alike.
    assert texts(row(100, 10, 997), row(300, 4, 1196.4), row(50, 20, 997), row(10, 100, 1000)) == [""] * 4
    # A cheap piece strays from the common ratio by the half-kopeck of its price, a misread quantity by more.
    alike = [row(100, 10, 997), row(300, 4, 1196.4), row(50, 20, 997)]
    assert texts(*alike, row(1000, 0.33, 330)) == [""] * 4 == texts(*alike, row(1000, 0.33, 325.5))
    assert texts(*alike, row(1000, 3.3, 3190)) == ["", "", "", CHECK_QUANTITY]
    # «25,000» read as 25000 in every row: the same ratio everywhere, and every number is wrong.
    assert texts(row(25000, 4, 100), row(3000, 7, 21), row(8000, 2, 16)) == [CHECK_QUANTITY] * 3


def test_a_cheap_piece_says_what_other_quantities_its_sum_fits():
    [check] = check_rows([row(1040, 0.12, 120, 144)])
    assert check.text == "" and check.fits is not None and check.fits[0] < 1000 < check.fits[1]
    assert check_rows([row(1100, 0.12, 120, 144)])[0].text == CHECK_QUANTITY
    assert check_rows([row(10, 100, 1000, 1200)])[0].fits is None, "a dear piece leaves no room"


@pytest.mark.parametrize("lost", [row(None, 5, 50), row(0, 5, 50), row(10, None, 50), row(10, 5, None)])
def test_a_row_read_in_part_is_checked_where_the_form_prints_money(lost):
    assert texts(*NET, lost) == ["", "", CHECK_UNREAD]


def test_a_document_without_money_is_whole_as_it_is():
    bare = [row(10, None, None), row(3, None, None)]
    assert texts(*bare, money_expected=False) == ["", ""]
    assert texts(*bare) == [CHECK_UNREAD] * 2
    assert texts() == []
