"""Ported from validator/src/test/java/org/mustangproject/validator/PDFValidatorTest.java
(the parts that do not depend on veraPDF's verdict)."""

from pathlib import Path

from conftest import RESOURCES

from mustang_validator import IrrecoverableValidationError, PDFValidator, ValidationContext, XMLValidator


def _contents(name: str) -> bytes:
    return (Path(RESOURCES) / name).read_bytes()


def _pdf_result(vc: ValidationContext, pv: PDFValidator, name: str) -> str:
    pv.set_filename_and_contents(name, _contents(name))
    vc.clear()
    try:
        pv.validate()
    except IrrecoverableValidationError:
        pass
    return pv.get_xml_result()


def test_pdf_xml_validation():
    vc = ValidationContext(None)
    pv = PDFValidator(vc)
    pdf_result = _pdf_result(vc, pv, "XMLinvalidV2PDF.pdf")
    xv = XMLValidator(vc)
    xv.set_string_content(pv.get_raw_xml())
    try:
        xv.validate()
    except IrrecoverableValidationError:
        pass
    xml_result = xv.get_xml_result()
    assert "valid" in pdf_result and '"invalid"' not in pdf_result
    assert '"invalid"' in xml_result

    vc.clear()
    pdf_result = _pdf_result(vc, pv, "validV1WithAdditionalData.pdf")
    xv = XMLValidator(vc)
    xv.set_string_content(pv.get_raw_xml())
    xv.validate()
    xml_result = xv.get_xml_result()
    assert "valid" in pdf_result and "invalid" not in pdf_result
    assert "valid" in xml_result and "invalid" not in xml_result


def test_xmp_validation():
    vc = ValidationContext(None)
    pv = PDFValidator(vc)

    actual = _pdf_result(vc, pv, "invalidXMP.pdf")
    assert '<error type="12">XMP Metadata: ConformanceLevel contains invalid value</error>' in actual

    # issue 18: properties given as attributes of rdf:Description are found
    actual = _pdf_result(vc, pv, "attributeBasedXMP_zugferd_2p0_EN16931_Einfach.pdf")
    assert "<error" not in actual

    actual = _pdf_result(vc, pv, "invalidXMP-ParseError.pdf")
    assert '<error type="28">XMP Metadata: Could not parse XMP metadata (XML invalid)</error>' in actual

    actual = _pdf_result(vc, pv, "103767-Invoice-2026-03-24-1.pdf")
    assert "<error" not in actual


def test_embedded_xml_and_signature():
    vc = ValidationContext(None)
    pv = PDFValidator(vc)
    _pdf_result(vc, pv, "validXRechnung.pdf")
    assert pv.get_raw_xml() is not None
    assert "CrossIndustryInvoice" in pv.get_raw_xml() or "Invoice" in pv.get_raw_xml()
