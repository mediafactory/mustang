"""Ported from validator/src/test/java/org/mustangproject/validator/ZUGFeRDValidatorTest.java.

The PDF/A part needs veraPDF; tests that depend on veraPDF's verdict are skipped
when it is not available. The overall status only depends on the XML part.
"""

import io

import pikepdf
import pytest

from conftest import count, report_root, resource, status

from mustang_validator import ZUGFeRDValidator
from mustang_validator.cli import main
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


@pytest.fixture(scope="module")
def pdf_without_pdfa_id(tmp_path_factory):
    """A hybrid PDF with a valid XML, but without the PDF/A identification in the XMP
    metadata, as written by Ghostscript when it falls back to a normal PDF."""
    path = tmp_path_factory.mktemp("pdf") / "noPdfaId.pdf"
    with pikepdf.open(resource("validXRechnung.pdf")) as pdf:
        with pdf.open_metadata(set_pikepdf_as_editor=False, update_docinfo=False) as xmp:
            for key in ("pdfaid:part", "pdfaid:conformance"):
                del xmp[key]
        pdf.save(path)
    return str(path)


# (not in the Java tests) the overall summary, was_completely_valid() and the exit code agree
@pytest.mark.parametrize("use_pdf_validity, overall, exit_code", [(False, "valid", 0), (True, "invalid", 255)])
def test_overall_result_of_pdf_without_pdfa_id(pdf_without_pdfa_id, capfdbinary, use_pdf_validity, overall, exit_code):
    zfv = ZUGFeRDValidator(verapdf=None)
    if use_pdf_validity:
        zfv.enable_use_of_pdf_validity_for_complete_validity()
    root = report_root(zfv.validate(pdf_without_pdfa_id))
    assert root.xpath("/validation/pdf//error/@type") == ["23"]  # Not a PDF/A-3
    assert status(root, "/validation/pdf/summary/@status") == "invalid"
    assert status(root, "/validation/xml/summary/@status") == "valid"
    assert status(root) == overall
    assert zfv.was_completely_valid() == (overall == "valid")
    assert not zfv.get_pdf_validity()

    # a reused validator does not keep the result of the previous file
    assert status(report_root(zfv.validate(resource("validXRechnung.pdf")))) == "valid"
    assert zfv.was_completely_valid()

    options = ["--no-pdfa", "--no-notices"] + (["--use-pdf-validity"] if use_pdf_validity else [])
    assert main(options + [pdf_without_pdfa_id]) == exit_code
    assert status(report_root(capfdbinary.readouterr().out.decode("utf-8"))) == overall


@pytest.mark.parametrize("name, overall", [
    ("validXRechnung.pdf", "valid"),
    ("invalidXRechnung.pdf", "invalid"),  # valid PDF, invalid XML
    ("corruptedV2PDF.pdf", "invalid"),  # no XML
    ("validXRV30.xml", "valid"),  # no PDF
    ("invalidXRV30.xml", "invalid"),
    ("doesNotExist.pdf", "invalid"),
])
def test_use_pdf_validity_changes_nothing_else(name, overall):
    zfv = ZUGFeRDValidator(verapdf=None)
    zfv.enable_use_of_pdf_validity_for_complete_validity()
    root = report_root(zfv.validate(resource(name)))
    assert status(root) == overall
    assert zfv.was_completely_valid() == (overall == "valid")


def test_report_structure():
    zfv = ZUGFeRDValidator()
    report = zfv.validate(resource("validV2.xml"))
    assert report.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    root = report_root(report)
    assert root.tag == "validation"
    assert root.get("filename") == "validV2.xml"
    assert root.find("xml/info/profile") is not None
    assert root.find("xml/info/rules/fired").text != "0"
