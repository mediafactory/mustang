"""Arithmetic check of an invoice.

The Java validator imports the invoice with ``ZUGFeRDInvoiceImporter``, which
recalculates it with ``TransactionCalculator``/``LineCalculator`` and throws an
``ArithmeticException`` if the calculated payable amount differs from the one in the
XML; ``XMLValidator`` reports that as warning (section 10). It then checks the totals
of sub invoice lines (GROUP/DETAIL).

This module ports exactly the parts of the importer that feed the calculation
(line items, document level allowances/charges, logistics charges, prepaid and
rounding amounts, totals) and the two calculator classes. ``decimal.Decimal`` with
``ROUND_HALF_UP`` stands in for ``java.math.BigDecimal``; scales are kept like
BigDecimal keeps them, so amounts are formatted identically.

Java sources:
  library/.../ZUGFeRD/ZUGFeRDInvoiceImporter.java (extractInto, calculation part)
  library/.../Item.java (constructor from a NodeList), Charge.java, Allowance.java
  library/.../ZUGFeRD/LineCalculator.java, TransactionCalculator.java
  library/.../util/NodeMap.java
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Context, Decimal, DivisionByZero, InvalidOperation, Overflow, localcontext
from typing import Dict, List, Optional

from .xmltools import local_name, text_content

# BigDecimal arithmetic is exact for +, - and *; a high precision makes Decimal behave alike.
_CTX = Context(prec=200, rounding=ROUND_HALF_UP, traps=[InvalidOperation, DivisionByZero, Overflow])

ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)


class CalculationArithmeticError(Exception):
    """Counterpart of ``java.lang.ArithmeticException``: the recalculated invoice does not
    match the given totals (or a division by zero happened)."""


class NumberFormatError(ValueError):
    """Counterpart of ``java.lang.NumberFormatException``."""


# ---------------------------------------------------------------------------
# BigDecimal helpers
# ---------------------------------------------------------------------------

_BIGDECIMAL_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def big_decimal(s: Optional[str]) -> Decimal:
    """``new BigDecimal(s)``: strict, no surrounding whitespace allowed."""
    if s is None:
        raise NumberFormatError("null")
    if not _BIGDECIMAL_RE.match(s):
        raise NumberFormatError("not a number: %r" % s)
    return Decimal(s)


def try_big_decimal(s: Optional[str]) -> Optional[Decimal]:
    """``NodeMap.getAsBigDecimal``: trimmed, ``None`` if not a number."""
    if s is None:
        return None
    try:
        return big_decimal(s.strip())
    except NumberFormatError:
        return None


def xmltools_try_big_decimal_str(s: str) -> Decimal:
    """``XMLTools.tryBigDecimal(String)``: 0.00 if not a number."""
    try:
        return big_decimal(s)
    except NumberFormatError:
        return Decimal("0.00")


def xmltools_try_big_decimal_node(node) -> Optional[Decimal]:
    """``XMLTools.tryBigDecimal(Node)``: value of the first child (not trimmed),
    ``None`` if empty, 0.00 if not a number."""
    value = node_value(node)
    if value == "":
        return None
    return xmltools_try_big_decimal_str(value)


def node_value(node) -> str:
    """``XMLTools.getNodeValue``: the value of the first child node."""
    if node is None:
        return ""
    if node.text is not None:
        return node.text
    if len(node):
        # first child is an element (or comment); its node value is null in DOM
        return ""
    return ""


def set_scale(value: Decimal, scale: int) -> Decimal:
    """``BigDecimal.setScale(scale, RoundingMode.HALF_UP)``."""
    return value.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP, context=_CTX)


def divide(dividend: Decimal, divisor: Decimal, scale: int) -> Decimal:
    """``BigDecimal.divide(divisor, scale, RoundingMode.HALF_UP)``."""
    if divisor == 0:
        raise CalculationArithmeticError("Division by zero" if dividend != 0 else "Division undefined")
    return set_scale(_CTX.divide(dividend, divisor), scale)


def scale_of(value: Decimal) -> int:
    return -value.as_tuple().exponent


def plain(value: Decimal) -> str:
    """``BigDecimal.toPlainString()`` (BigDecimal has no negative zero)."""
    if value == 0:
        value = abs(value)
    return format(value, "f")


# ---------------------------------------------------------------------------
# NodeMap
# ---------------------------------------------------------------------------


class NodeMap:
    """Port of ``org.mustangproject.util.NodeMap``: the child elements of a node by local name."""

    def __init__(self, node):
        self._map: Dict[str, List] = {}
        for child in node:
            if isinstance(child.tag, str):
                self._map.setdefault(local_name(child), []).append(child)

    def get_node(self, *names):
        for name in names:
            nodes = self._map.get(name)
            if nodes:
                return nodes[0]
        return None

    def get_as_node_map(self, *names) -> Optional["NodeMap"]:
        node = self.get_node(*names)
        if node is not None and _has_child_nodes(node):
            return NodeMap(node)
        return None

    def get_as_string(self, *names) -> Optional[str]:
        node = self.get_node(*names)
        return None if node is None else text_content(node)

    def get_as_big_decimal(self, *names) -> Optional[Decimal]:
        return try_big_decimal(self.get_as_string(*names))

    def get_all_nodes(self, *names) -> List:
        result = []
        for name in names:
            result.extend(self._map.get(name, []))
        return result


def _has_child_nodes(node) -> bool:
    return node.text is not None or len(node) > 0


# ---------------------------------------------------------------------------
# invoice model (only what the calculation needs)
# ---------------------------------------------------------------------------


@dataclass
class AllowanceCharge:
    """``Charge``/``Allowance`` of the Java library."""

    is_charge: bool
    total_amount: Optional[Decimal] = None
    percent: Optional[Decimal] = None
    basis_amount: Optional[Decimal] = None
    tax_percent: Optional[Decimal] = None
    tax_category_code: Optional[str] = None

    def get_total_amount(self, provider) -> Decimal:
        """``getTotalAmount(IAbsoluteValueProvider)``."""
        if self.total_amount is not None:
            return self.total_amount
        if self.percent is not None:
            value = provider.get_value()
            single_price = value * (ONE - divide(self.percent, HUNDRED, 18))
            single_price_diff = value - single_price
            quantity = provider.get_quantity()
            if quantity is None:
                raise TypeError("quantity of the item is missing")
            return single_price_diff * quantity
        raise RuntimeError("percent must be set")

    def get_absolute_total_amount(self) -> Optional[Decimal]:
        """``getTotalAmount()`` without value provider: ``None`` for percentual ones."""
        if self.total_amount is not None:
            return self.total_amount
        if self.percent is None:
            raise RuntimeError("totalAmount must be set")
        return None


@dataclass
class LogisticsServiceCharge:
    applied_amount: Decimal
    tax_percent: Optional[Decimal] = None
    tax_category_code: Optional[str] = None


@dataclass
class Product:
    vat_percent: Optional[Decimal] = None
    tax_category_code: Optional[str] = None
    allowances: List[AllowanceCharge] = field(default_factory=list)
    charges: List[AllowanceCharge] = field(default_factory=list)

    def get_tax_category_code(self) -> str:
        """``Product.getTaxCategoryCode()`` incl. the default of ``IZUGFeRDExportableProduct``."""
        if self.tax_category_code is not None:
            return self.tax_category_code
        if self.vat_percent is None or self.vat_percent == 0:
            return "Z"
        return "S"


@dataclass
class Item:
    price: Decimal = ZERO
    quantity: Optional[Decimal] = None
    basis_quantity: Decimal = ONE
    product: Optional[Product] = None
    id: Optional[str] = None
    parent_line_id: Optional[str] = None
    line_status_reason_code: Optional[str] = None
    line_total_amount: Optional[Decimal] = None
    item_allowances: List[AllowanceCharge] = field(default_factory=list)
    item_charges: List[AllowanceCharge] = field(default_factory=list)

    def is_calculation_relevant(self) -> bool:
        """GROUP and INFORMATION sub invoice lines do not count."""
        return self.line_status_reason_code is None or self.line_status_reason_code == "DETAIL"

    def get_calculation(self) -> "LineCalculator":
        return LineCalculator(self)


@dataclass
class Invoice:
    root_local_name: str = ""
    items: List[Item] = field(default_factory=list)
    charges: List[AllowanceCharge] = field(default_factory=list)
    allowances: List[AllowanceCharge] = field(default_factory=list)
    logistics_charges: List[LogisticsServiceCharge] = field(default_factory=list)
    total_prepaid_amount: Optional[Decimal] = None
    rounding_amount: Optional[Decimal] = None
    expected_grand_total: Optional[Decimal] = None
    due_payable_amount: Optional[Decimal] = None


# ---------------------------------------------------------------------------
# parsing (port of the calculation relevant part of the importer)
# ---------------------------------------------------------------------------


def _first(tree, xpath: str):
    nodes = tree.xpath(xpath)
    return nodes[0] if nodes else None


def _parse_allowance_charge_from_nodemap(nm: NodeMap, amount_name: str, percent_name: str,
                                         basis_name: Optional[str], is_charge: bool,
                                         trim: bool) -> AllowanceCharge:
    def value(name):
        s = nm.get_as_string(name)
        if s is None:
            return None
        return big_decimal(s.strip() if trim else s)

    ac = AllowanceCharge(is_charge=is_charge)
    ac.total_amount = value(amount_name)
    if basis_name is not None:
        ac.basis_amount = value(basis_name)
    ac.percent = value(percent_name)
    return ac


def _required_string(nm: NodeMap, name: str) -> str:
    s = nm.get_as_string(name)
    if s is None:  # Optional.get() on an empty Optional
        raise RuntimeError("No value present")
    return s


def parse_item(node) -> Item:
    """Port of ``new Item(NodeList, recalcPrice=false)``, restricted to calculation data."""
    item = Item()
    item_map = NodeMap(node)

    # UBL: cac:Item
    icnm = item_map.get_as_node_map("Item")
    if icnm is not None:
        item.product = Product()
        tax = icnm.get_as_node_map("ClassifiedTaxCategory")
        if tax is not None:
            percent = tax.get_as_big_decimal("Percent")
            if percent is not None:
                item.product.vat_percent = percent

    adld = item_map.get_as_node_map("AssociatedDocumentLineDocument")
    if adld is not None:
        s = adld.get_as_string("LineID")
        if s is not None:
            item.id = s
        s = adld.get_as_string("ParentLineID")
        if s is not None:
            item.parent_line_id = s
        s = adld.get_as_string("LineStatusReasonCode")
        if s is not None:
            item.line_status_reason_code = s

    # UBL: cac:Price
    price_map = item_map.get_as_node_map("Price")
    if price_map is not None:
        v = price_map.get_as_big_decimal("PriceAmount")
        if v is not None:
            item.price = v
        v = price_map.get_as_big_decimal("BaseQuantity")
        if v is not None:
            item.basis_quantity = v
        atac = price_map.get_as_node_map("AllowanceCharge")
        if atac is not None:
            charge_indicator = atac.get_as_string("ChargeIndicator")
            actual = atac.get_as_big_decimal("Amount")
            if charge_indicator is not None and actual is not None:
                is_charge = charge_indicator.lower() == "true"
                ac = AllowanceCharge(is_charge=is_charge, total_amount=actual)
                percent = atac.get_as_string("MultiplierFactorNumeric")
                if percent is not None:
                    ac.percent = big_decimal(percent)
                basis = atac.get_as_string("BaseAmount")
                if basis is not None:
                    ac.basis_amount = big_decimal(basis)
                if item.product is None:  # Java would fail with a NullPointerException
                    item.product = Product()
                if is_charge:
                    item.product.charges.append(ac)
                    item.price = item.price - actual
                else:
                    item.product.allowances.append(ac)
                    item.price = item.price + actual

    quantity_node = item_map.get_node("InvoicedQuantity", "CreditedQuantity")
    if quantity_node is not None:
        item.quantity = big_decimal(text_content(quantity_node).strip())

    s = item_map.get_as_string("ID")
    if s is not None:
        item.id = s

    if item.product is None:  # CII
        item.product = Product()

    agreement = item_map.get_as_node_map("SpecifiedLineTradeAgreement", "SpecifiedSupplyChainTradeAgreement")
    if agreement is not None:
        net_price = agreement.get_as_node_map("NetPriceProductTradePrice")
        if net_price is not None:
            v = net_price.get_as_big_decimal("ChargeAmount")
            if v is not None:
                item.price = v
            v = net_price.get_as_big_decimal("BasisQuantity")
            if v is not None:
                item.basis_quantity = v
        gross_price = agreement.get_as_node_map("GrossPriceProductTradePrice")
        if gross_price is not None:
            for atac_node in gross_price.get_all_nodes("AppliedTradeAllowanceCharge"):
                atac = NodeMap(atac_node)
                ci = atac.get_as_node_map("ChargeIndicator")
                if ci is None:
                    continue
                is_charge_string = _required_string(ci, "Indicator")
                is_charge = is_charge_string.lower() != "false"
                ac = _parse_allowance_charge_from_nodemap(atac, "ActualAmount", "CalculationPercent",
                                                          "BasisAmount", is_charge, trim=True)
                total = ac.get_absolute_total_amount()
                if total is None:  # BigDecimal.add(null) in Java
                    raise TypeError("percentual gross price %s without ActualAmount"
                                    % ("charge" if is_charge else "allowance"))
                if is_charge:
                    item.product.charges.append(ac)
                    item.price = item.price - total
                else:
                    item.product.allowances.append(ac)
                    item.price = item.price + total

    delivery = item_map.get_as_node_map("SpecifiedLineTradeDelivery", "SpecifiedSupplyChainTradeDelivery")
    if delivery is not None:
        billed = delivery.get_node("BilledQuantity", "RequestedQuantity", "DespatchedQuantity")
        if billed is not None:
            item.quantity = xmltools_try_big_decimal_str(text_content(billed).strip())

    settlement = item_map.get_as_node_map("SpecifiedLineTradeSettlement", "SpecifiedSupplyChainTradeSettlement")
    if settlement is not None:
        tax = settlement.get_as_node_map("ApplicableTradeTax")
        if tax is not None:
            percent = tax.get_as_big_decimal("RateApplicablePercent", "ApplicablePercent")
            if percent is not None:
                item.product.vat_percent = percent
            category = tax.get_as_string("CategoryCode")
            if category is not None:
                item.product.tax_category_code = category
        for stac_node in settlement.get_all_nodes("SpecifiedTradeAllowanceCharge"):
            stac = NodeMap(stac_node)
            ci = stac.get_as_node_map("ChargeIndicator")
            if ci is None:
                continue
            is_charge = _required_string(ci, "Indicator").lower() != "false"
            ac = _parse_allowance_charge_from_nodemap(stac, "ActualAmount", "CalculationPercent",
                                                      "BasisAmount", is_charge, trim=True)
            (item.item_charges if is_charge else item.item_allowances).append(ac)
        summation = settlement.get_as_node_map("SpecifiedTradeSettlementLineMonetarySummation")
        if summation is not None:
            line_total = summation.get_as_big_decimal("LineTotalAmount")
            if line_total is not None:
                item.line_total_amount = set_scale(line_total, max(2, scale_of(line_total)))

    # UBL: line level cac:AllowanceCharge
    for ac_node in item_map.get_all_nodes("AllowanceCharge"):
        stac = NodeMap(ac_node)
        is_charge = _required_string(stac, "ChargeIndicator").lower() != "false"
        ac = _parse_allowance_charge_from_nodemap(stac, "Amount", "MultiplierFactorNumeric", None,
                                                  is_charge, trim=False)
        (item.item_charges if is_charge else item.item_allowances).append(ac)

    return item


_XP_GRAND_TOTAL = (
    '//*[local-name()="SpecifiedTradeSettlementMonetarySummation"]/*[local-name()="GrandTotalAmount"]'
    '|//*[local-name()="SpecifiedTradeSettlementHeaderMonetarySummation"]/*[local-name()="GrandTotalAmount"]'
    '|//*[local-name()="LegalMonetaryTotal"]/*[local-name()="TaxInclusiveAmount"]'
)
_XP_PREPAID = '//*[local-name()="TotalPrepaidAmount"]|//*[local-name()="PrepaidAmount"]'
_XP_DUE_PAYABLE = (
    '//*[local-name()="SpecifiedTradeSettlementHeaderMonetarySummation"]/*[local-name()="DuePayableAmount"]'
    '|//*[local-name()="LegalMonetaryTotal"]/*[local-name()="PayableAmount"]'
)
_XP_ROUNDING = (
    'string(//*[local-name()="SpecifiedTradeSettlementHeaderMonetarySummation"]/*[local-name()="RoundingAmount"]'
    '|//*[local-name()="LegalMonetaryTotal"]/*[local-name()="PayableRoundingAmount"])'
)
_XP_ITEMS = (
    '//*[local-name()="IncludedSupplyChainTradeLineItem"]|//*[local-name()="InvoiceLine"]'
    '|//*[local-name()="CreditNoteLine"]'
)
_XP_DOC_ALLOWANCE_CHARGE = (
    '//*[local-name()="ApplicableHeaderTradeSettlement"]/*[local-name()="SpecifiedTradeAllowanceCharge"]'
    '|/*[local-name()="Invoice" or local-name()="CreditNote"]/*[local-name()="AllowanceCharge"]'
)
_XP_LOGISTICS = '//*[local-name()="ApplicableHeaderTradeSettlement"]/*[local-name()="SpecifiedLogisticsServiceCharge"]'


def _trim_or_none(node) -> str:
    return text_content(node).strip()


def _parse_document_allowance_charge(node) -> AllowanceCharge:
    is_charge = True
    charge_amount = basis_amount = percent = tax_percent = category_code = None
    for child in node:
        if not isinstance(child.tag, str):
            continue
        name = local_name(child)
        if name == "ChargeIndicator":
            text = text_content(child).strip().lower()
            if text == "false":  # UBL (or CII, whose Indicator text is the whole content)
                is_charge = False
            elif text == "true":
                is_charge = True
            else:  # CII
                for indicator in child:
                    if isinstance(indicator.tag, str) and local_name(indicator) == "Indicator":
                        is_charge = _trim_or_none(indicator).lower() == "true"
        elif name in ("ActualAmount", "Amount"):
            charge_amount = _trim_or_none(child)
        elif name in ("BasisAmount", "BaseAmount"):
            basis_amount = _trim_or_none(child)
        elif name in ("CalculationPercent", "MultiplierFactorNumeric"):
            percent = _trim_or_none(child)
        elif name in ("CategoryTradeTax", "TaxCategory"):
            for tax_child in child:
                if not isinstance(tax_child.tag, str):
                    continue
                tax_name = local_name(tax_child)
                if tax_name in ("RateApplicablePercent", "ApplicablePercent", "Percent"):
                    tax_percent = _trim_or_none(tax_child)
                if tax_name in ("CategoryCode", "ID"):
                    category_code = _trim_or_none(tax_child)
    ac = AllowanceCharge(is_charge=is_charge)
    if charge_amount is not None:
        ac.total_amount = big_decimal(charge_amount)
    if percent is not None:
        ac.percent = big_decimal(percent)
    if tax_percent is not None:
        ac.tax_percent = big_decimal(tax_percent)
    if basis_amount is not None:
        ac.basis_amount = big_decimal(basis_amount)
    if category_code is not None:
        ac.tax_category_code = category_code
    return ac


def parse_invoice(tree) -> Invoice:
    """Read the calculation relevant data of a CII (ZUGFeRD 1/2, Factur-X, Order-X) or
    UBL document (parsed with :func:`mustang_validator.xmltools.parse_xml`)."""
    with localcontext(_CTX):
        return _parse_invoice(tree)


def _parse_invoice(tree) -> Invoice:
    invoice = Invoice(root_local_name=local_name(tree.getroot()))

    node = _first(tree, _XP_GRAND_TOTAL)
    if node is not None:
        invoice.expected_grand_total = xmltools_try_big_decimal_node(node)
    node = _first(tree, _XP_PREPAID)
    if node is not None:
        invoice.total_prepaid_amount = xmltools_try_big_decimal_node(node)
    node = _first(tree, _XP_DUE_PAYABLE)
    if node is not None:
        invoice.due_payable_amount = xmltools_try_big_decimal_node(node)

    rounding = str(tree.xpath(_XP_ROUNDING))
    if rounding != "":
        invoice.rounding_amount = big_decimal(rounding.strip())

    for item_node in tree.xpath(_XP_ITEMS):
        invoice.items.append(parse_item(item_node))

    if invoice.items:
        for ac_node in tree.xpath(_XP_DOC_ALLOWANCE_CHARGE):
            ac = _parse_document_allowance_charge(ac_node)
            (invoice.charges if ac.is_charge else invoice.allowances).append(ac)
        for lsc_node in tree.xpath(_XP_LOGISTICS):
            amount = tax_percent = None
            for child in lsc_node:
                if not isinstance(child.tag, str):
                    continue
                name = local_name(child)
                if name == "AppliedAmount":
                    amount = _trim_or_none(child)
                elif name == "AppliedTradeTax":
                    for tax_child in child:
                        if isinstance(tax_child.tag, str) and local_name(tax_child) == "RateApplicablePercent":
                            tax_percent = _trim_or_none(tax_child)
            if amount is not None:
                lsc = LogisticsServiceCharge(applied_amount=big_decimal(amount))
                if tax_percent is not None:
                    lsc.tax_percent = big_decimal(tax_percent)
                invoice.logistics_charges.append(lsc)
    return invoice


# ---------------------------------------------------------------------------
# calculators
# ---------------------------------------------------------------------------


class _ValueProvider:
    def __init__(self, value_fn, quantity_fn):
        self._value_fn = value_fn
        self._quantity_fn = quantity_fn

    def get_value(self) -> Decimal:
        return self._value_fn()

    def get_quantity(self) -> Optional[Decimal]:
        return self._quantity_fn()


class LineCalculator:
    """Port of ``org.mustangproject.ZUGFeRD.LineCalculator``."""

    def __init__(self, item: Item):
        basis_quantity = set_scale(ONE, 4) if item.basis_quantity == 0 else item.basis_quantity

        # item level: percentages refer to the line amount (qty * price / basisQty)
        item_basis_provider = _ValueProvider(lambda: divide(item.price, basis_quantity, 18), lambda: item.quantity)

        allowance_item_total = ZERO
        for allowance in item.item_allowances:
            allowance_item_total = allowance_item_total + allowance.get_total_amount(item_basis_provider)
        for charge in item.item_charges:
            allowance_item_total = allowance_item_total - charge.get_total_amount(item_basis_provider)

        vat_percent = item.product.vat_percent if item.product is not None else None
        if vat_percent is None:
            vat_percent = ZERO
        multiplicator = _CTX.divide(vat_percent, HUNDRED)

        quantity = item.quantity if item.quantity is not None else ZERO

        self.price = item.price
        self.price_gross = item.price

        # product level: adjusts the per unit price
        per_unit_provider = _ValueProvider(lambda: item.price, lambda: ONE)
        delta = ZERO
        if item.product is not None:
            for allowance in item.product.allowances:
                delta = delta - allowance.get_total_amount(per_unit_provider)
            for charge in item.product.charges:
                delta = delta + charge.get_total_amount(per_unit_provider)
        self.price = self.price + delta

        line_charge = ZERO
        line_allowance = ZERO
        net = divide(quantity * self.price, basis_quantity, 18) + line_charge - line_allowance
        net = net - set_scale(allowance_item_total, 2)
        net = set_scale(net, 2)
        if net == 0 and scale_of(net) == 2 and item.line_status_reason_code == "GROUP":
            # GROUP lines may omit the optional LineTotalAmount; then the calculated zero is kept
            if item.line_total_amount is not None:
                net = item.line_total_amount
        self.item_total_net_amount: Decimal = net
        self.item_total_vat_amount: Decimal = net * multiplicator


@dataclass
class VATAmount:
    basis: Decimal
    calculated: Decimal
    category_code: Optional[str]
    applicable_percent: Optional[Decimal]


class TransactionCalculator:
    """Port of ``org.mustangproject.ZUGFeRD.TransactionCalculator`` (calculation part)."""

    def __init__(self, invoice: Invoice):
        self.trans = invoice

    # IAbsoluteValueProvider, used for percentual document level allowances/charges
    def get_value(self) -> Decimal:
        return self.get_total()

    def get_quantity(self) -> Decimal:
        return ONE

    def get_total_prepaid(self) -> Decimal:
        if self.trans.total_prepaid_amount is None:
            return ZERO
        return set_scale(self.trans.total_prepaid_amount, 2)

    def _rounded_total_amount(self, ac: AllowanceCharge) -> Decimal:
        return set_scale(ac.get_total_amount(self), 2)

    def _sum_allowance_charge(self, percent: Optional[Decimal], charges: List[AllowanceCharge]) -> Decimal:
        res = ZERO
        for charge in charges:
            if percent is None or charge.tax_percent == percent:
                res = res + self._rounded_total_amount(charge)
        return res

    def get_charges_for_percent(self, percent: Optional[Decimal]) -> Decimal:
        res = self._sum_allowance_charge(percent, self.trans.charges)
        logistics = ZERO
        for charge in self.trans.logistics_charges:
            if percent is None or charge.tax_percent == percent:
                logistics = logistics + charge.applied_amount
        return res + logistics

    def get_allowances_for_percent(self, percent: Optional[Decimal]) -> Decimal:
        return self._sum_allowance_charge(percent, self.trans.allowances)

    def get_total(self) -> Decimal:
        total = ZERO
        for item in self.trans.items:
            if item.is_calculation_relevant():
                total = total + LineCalculator(item).item_total_net_amount
        return total

    def get_tax_basis(self) -> Decimal:
        return set_scale(
            self.get_total()
            + set_scale(self.get_charges_for_percent(None), 2)
            - set_scale(self.get_allowances_for_percent(None), 2),
            2,
        )

    @staticmethod
    def _find(vat_amounts: List[VATAmount], category: Optional[str], percent: Decimal) -> Optional[VATAmount]:
        for va in vat_amounts:
            if va.category_code == category and (
                (va.applicable_percent is None and percent is None)
                or (va.applicable_percent is not None and percent == va.applicable_percent)
            ):
                return va
        return None

    @staticmethod
    def _merge(vat_amounts: List[VATAmount], new: VATAmount) -> None:
        current = TransactionCalculator._find(vat_amounts, new.category_code, new.applicable_percent)
        if current is None:
            vat_amounts.append(new)
        else:
            current.basis = current.basis + new.basis
            current.calculated = current.calculated + new.calculated

    def get_vat_amount_list(self) -> List[VATAmount]:
        vat_amounts: List[VATAmount] = []
        for item in self.trans.items:
            if not item.is_calculation_relevant():
                continue
            product = item.product or Product()
            percent = product.vat_percent if product.vat_percent is not None else ZERO
            lc = LineCalculator(item)
            self._merge(vat_amounts, VATAmount(lc.item_total_net_amount, lc.item_total_vat_amount,
                                               product.get_tax_category_code(), percent))
        for charge in self.trans.charges:
            if charge.tax_percent is not None:
                category = charge.tax_category_code if charge.tax_category_code is not None else "S"
                basis = self._rounded_total_amount(charge)
                self._merge(vat_amounts, VATAmount(basis, basis * _CTX.divide(charge.tax_percent, HUNDRED),
                                                   category, charge.tax_percent))
        for allowance in self.trans.allowances:
            if allowance.tax_percent is not None:
                category = allowance.tax_category_code if allowance.tax_category_code is not None else "S"
                basis = -self._rounded_total_amount(allowance)
                self._merge(vat_amounts, VATAmount(basis, basis * _CTX.divide(allowance.tax_percent, HUNDRED),
                                                   category, allowance.tax_percent))
        for lsc in self.trans.logistics_charges:
            if lsc.tax_percent is not None:
                category = lsc.tax_category_code if lsc.tax_category_code is not None else "S"
                basis = lsc.applied_amount
                self._merge(vat_amounts, VATAmount(basis, basis * _CTX.divide(lsc.tax_percent, HUNDRED),
                                                   category, lsc.tax_percent))
        return vat_amounts

    def get_grand_total(self) -> Decimal:
        basis = self.get_tax_basis()
        vat = ZERO
        for va in self.get_vat_amount_list():
            vat = vat + set_scale(va.calculated, 2)
        return vat + basis

    def get_due_payable(self) -> Decimal:
        res = self.get_grand_total() - self.get_total_prepaid()
        if self.trans.rounding_amount is not None:
            res = res + self.trans.rounding_amount
        return res


# ---------------------------------------------------------------------------
# the checks
# ---------------------------------------------------------------------------


def check_payable_total(invoice: Invoice) -> None:
    """Recalculate the invoice and compare the payable amount with the XML
    (end of ``ZUGFeRDInvoiceImporter.extractInto``).

    :raises CalculationArithmeticError: if they differ
    """
    if not invoice.items:
        return  # the importer only recalculates invoices with lines
    if invoice.root_local_name == "SCRDMCCBDACIDAMessageStructure":
        return  # Deliver-X has no amounts to check
    with localcontext(_CTX):
        tc = TransactionCalculator(invoice)
        calculated = plain(tc.get_due_payable())
        from_xml_value = invoice.due_payable_amount if invoice.due_payable_amount is not None \
            else invoice.expected_grand_total
        if from_xml_value is None:  # NullPointerException in Java
            raise TypeError("neither DuePayableAmount/PayableAmount nor GrandTotalAmount/TaxInclusiveAmount found")
        from_xml = plain(set_scale(from_xml_value, 2))
        if calculated != from_xml:
            more_details = ""
            try:
                more_details = " with tax basis %s and with positions %s = %s" % (
                    plain(tc.get_tax_basis()),
                    plain(tc.get_total()),
                    " + ".join(plain(LineCalculator(i).item_total_net_amount) for i in invoice.items),
                )
                if invoice.rounding_amount is not None:
                    more_details += " and rounding amount " + plain(invoice.rounding_amount)
            except Exception:  # noqa: BLE001 - details are optional, like in Java
                pass
            raise CalculationArithmeticError(
                "Payable total in XML is %s, but calculated total is %s%s" % (from_xml, calculated, more_details)
            )


def sub_invoice_line_mismatches(invoice: Invoice) -> List[str]:
    """Port of ``XMLValidator.checkSubInvoiceLineHierarchy``: messages for every GROUP line
    whose total differs from the sum of its direct DETAIL and GROUP child lines."""
    items = invoice.items
    if not items or not any(i.line_status_reason_code is not None for i in items):
        return []
    messages = []
    with localcontext(_CTX):
        for item in items:
            if item.line_status_reason_code != "GROUP" or item.id is None:
                continue
            group_id = item.id
            child_sum = ZERO
            for status in ("DETAIL", "GROUP"):
                for child in items:
                    if child.parent_line_id == group_id and child.line_status_reason_code == status:
                        child_sum = child_sum + LineCalculator(child).item_total_net_amount
            group_total = LineCalculator(item).item_total_net_amount
            if child_sum != group_total:
                messages.append(
                    "Sub invoice line hierarchy mismatch: GROUP line %s has total %s but sum of child lines is %s"
                    % (group_id, plain(group_total), plain(child_sum))
                )
    return messages
