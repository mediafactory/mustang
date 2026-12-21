"""Unit tests of the BigDecimal emulation and the calculators (no Saxon needed)."""

from decimal import Decimal

import pytest

from mustang_validator.arithmetic import (
    AllowanceCharge,
    CalculationArithmeticError,
    Invoice,
    Item,
    LineCalculator,
    NumberFormatError,
    Product,
    TransactionCalculator,
    big_decimal,
    check_payable_total,
    divide,
    plain,
    set_scale,
)


def test_big_decimal_is_strict():
    assert big_decimal("12.50") == Decimal("12.50")
    assert big_decimal("1E+2") == Decimal("100")
    for bad in (" 1", "1 ", "1_000", "NaN", "Infinity", "", "1,5"):
        with pytest.raises(NumberFormatError):
            big_decimal(bad)


def test_rounding_like_bigdecimal():
    assert plain(set_scale(Decimal("2.345"), 2)) == "2.35"
    assert plain(set_scale(Decimal("-2.345"), 2)) == "-2.35"
    assert plain(set_scale(Decimal("-0.001"), 2)) == "0.00"  # BigDecimal has no negative zero
    assert plain(divide(Decimal("10"), Decimal("3"), 18)) == "3.333333333333333333"
    with pytest.raises(CalculationArithmeticError):
        divide(Decimal(1), Decimal(0), 2)


def _item(price, quantity, vat="19", basis="1", category="S"):
    return Item(price=Decimal(price), quantity=Decimal(quantity), basis_quantity=Decimal(basis),
                product=Product(vat_percent=Decimal(vat), tax_category_code=category))


def test_line_calculator():
    item = _item("10.00", "3")
    item.item_allowances.append(AllowanceCharge(is_charge=False, percent=Decimal("10")))
    lc = LineCalculator(item)
    assert plain(lc.item_total_net_amount) == "27.00"


def test_transaction_calculator_and_check():
    invoice = Invoice(root_local_name="CrossIndustryInvoice")
    invoice.items = [_item("100.00", "1"), _item("50.00", "2", vat="7")]
    invoice.allowances = [AllowanceCharge(is_charge=False, total_amount=Decimal("10.00"),
                                          tax_percent=Decimal("19"), tax_category_code="S")]
    tc = TransactionCalculator(invoice)
    assert plain(tc.get_tax_basis()) == "190.00"
    # 90 * 19% = 17.10, 100 * 7% = 7.00
    assert plain(tc.get_grand_total()) == "214.10"

    invoice.due_payable_amount = Decimal("214.10")
    check_payable_total(invoice)

    invoice.due_payable_amount = Decimal("214.11")
    with pytest.raises(CalculationArithmeticError, match="Payable total in XML is 214.11, but calculated total is 214.10"):
        check_payable_total(invoice)
