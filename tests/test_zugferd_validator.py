"""Ported from validator/src/test/java/org/mustangproject/validator/ZUGFeRDValidatorTest.java.

The PDF/A part needs veraPDF; tests that depend on veraPDF's verdict are skipped
when it is not available. The overall status only depends on the XML part.
"""

import pytest

from conftest import count, report_root, resource, status

from mustang_validator import ZUGFeRDValidator
from mustang_validator.pdf_validator import find_verapdf

requires_verapdf = pytest.mark.skipif(find_verapdf() is None, reason="veraPDF is not available")


def validate(name, **options):
    zfv = ZUGFeRDValidator()
    for option, enabled in options.items():
        if enabled:
            getattr(zfv, option)()
    report = zfv.validate(resource(name))
    return zfv, report_root(report)


def test_pdf_with_pdfa_errors_but_valid_xml():
    _, root = validate("invalidPDF.pdf")
    assert status(root, "/validation/xml/summary/@status") == "valid"
    assert status(root) == "valid"


@requires_verapdf
def test_pdf_with_pdfa_errors_is_invalid_pdf():
    _, root = validate("invalidPDF.pdf")
    assert status(root, "/validation/pdf/summary/@status") == "invalid"


@requires_verapdf
def test_pdfa_3a():
    _, root = validate("zugferd_2p1_EXTENDED_PDFA-3A.pdf")
    assert status(root, "/validation/pdf/summary/@status") == "valid"


@pytest.mark.parametrize("name", ["validAvoir_FR_type380_BASICWL.pdf", "validXRechnung.pdf"])
def test_valid_pdfs(name):
    _, root = validate(name)
    assert status(root) == "valid"


def test_invalid_xrechnung_pdf():
    _, root = validate("invalidXRechnung.pdf")
    assert status(root) == "invalid"


def test_bytes_and_streams():
    with open(resource("validXRechnung.pdf"), "rb") as f:
        data = f.read()
    zfv = ZUGFeRDValidator()
    assert status(report_root(zfv.validate(data, "validXRechnung.pdf"))) == "valid"
    import io

    assert status(report_root(zfv.validate(io.BytesIO(data), "validXRechnung.pdf"))) == "valid"
    assert status(report_root(zfv.validate(b"", "/does/not/exist"))) == "invalid"


def test_v1_xml_validation():
    _, root = validate("invalidV1addition.xml")
    assert count(root, "//error") != 0
    assert status(root) == "invalid"
    assert status(root, "/validation/xml/summary/@status") == "invalid"


def test_xrechnung_23():
    _, root = validate("validXRV23.xml")
    assert count(root, "//error") == 0
    assert count(root, "//notice") == 0
    assert status(root) == "valid"


def test_xrechnung_30():
    _, root = validate("validXRV30.xml")
    assert count(root, "//error") == 0
    assert count(root, "//notice") == 1
    assert status(root) == "valid"

    _, root = validate("invalidXRV30.xml")
    assert count(root, "//error") == 4
    assert count(root, "//warning") == 1
    assert count(root, "//notice") == 1
    assert status(root) == "invalid"


def test_zf2_with_xrechnung_notices():
    _, root = validate("validV2.xml")
    assert count(root, "//error") == 0
    assert count(root, "//warning") == 4  # 3 warnings of empty elements + 1 not used
    assert count(root, "//notice") == 9  # notices regarding XRechnung 3.0
    assert status(root) == "valid"


def test_french_xml():
    _, root = validate("validV2FR.xml")
    assert count(root, "//error") == 0
    assert count(root, "//warning") == 0
    assert count(root, "//notice") == 0
    assert status(root) == "valid"


def test_vat_o():
    _, root = validate("valid_with_VAT_O.xml")
    assert status(root, "/validation/xml/summary/@status") == "valid"


def test_reused_validator():
    zfv = ZUGFeRDValidator()
    zfv.validate(resource("validV2.xml"))
    root = report_root(zfv.validate(resource("corruptedV2PDF.pdf")))
    assert count(root, "/validation/xml") == 0

    zfv = ZUGFeRDValidator()
    zfv.validate(resource("validV2.xml"))
    zfv.validate("/does/not/exist")
    assert zfv.has_options_error()


def test_schematron_runtime_error_makes_xml_invalid():
    with open(resource("roundingDifferenceIsInTolerance.xml"), "r", encoding="utf-8") as f:
        xml = f.read()
    tax_total = '<ram:TaxTotalAmount currencyID="EUR">135.04</ram:TaxTotalAmount>'
    assert tax_total in xml
    two_tax_totals = xml.replace(tax_total, tax_total + tax_total).encode("utf-8")
    root = report_root(ZUGFeRDValidator().validate(two_tax_totals, "twoTaxTotals.xml"))
    assert status(root, "/validation/xml/summary/@status") == "invalid"
    assert status(root) == "invalid"


def test_fail_on_warnings():
    zfv, root = validate("validV2.xml")
    assert count(root, "//error") == 0
    assert status(root) == "valid"
    assert zfv.was_completely_valid()

    zfv, root = validate("validV2.xml", enable_fail_on_warnings=True)
    assert count(root, "//error") == 0
    assert status(root, "/validation/xml/summary/@status") == "invalid"
    assert status(root) == "invalid"
    assert not zfv.was_completely_valid()

    zfv, root = validate("validV2FR.xml", enable_fail_on_warnings=True)
    assert count(root, "//warning") == 0


def test_report_structure():
    zfv = ZUGFeRDValidator()
    report = zfv.validate(resource("validV2.xml"))
    assert report.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    root = report_root(report)
    assert root.tag == "validation"
    assert root.get("filename") == "validV2.xml"
    assert root.find("xml/info/profile") is not None
    assert root.find("xml/info/rules/fired").text != "0"
