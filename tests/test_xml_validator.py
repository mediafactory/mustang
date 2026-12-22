"""Ported from validator/src/test/java/org/mustangproject/validator/XMLValidatorTest.java."""

import re

import pytest

from conftest import count, report_root, resource, status, validate_xml_file

from mustang_validator import ESeverity, ValidationContext, XMLValidator, __version__


def test_unsupported_profile():
    _, root, report = validate_xml_file("invalidV2Profile.xml")
    assert '<error type="25"' in report


def test_minimum_profile_no_exception():
    # Upstream only asserts that no IrrecoverableValidationError is raised; the check for
    # "In Deutschland sind die Profile MINIMUM und BASIC WL nur als Buchungshilfe ..."
    # is commented out in XMLValidatorTest.java.
    xv = XMLValidator(ValidationContext(None))
    xv.set_filename(resource("FAIL_zugferd_2p1_MINIMUM_Rechnung_380.xml"))
    xv.validate()
    assert "<error" in xv.get_xml_result()


def test_valid_basic():
    _, root, report = validate_xml_file("validV2Basic.xml")
    assert status(root) == "valid"
    assert '<validator version="%s">' % __version__ in report


def test_valid_rabatte_abschlag():
    _, root, _ = validate_xml_file("ZUGFeRD-invoice_rabatte_3_abschlag_duepayableamount.xml")
    assert status(root) == "valid"


def test_invalid_avoir_minimum():
    _, root, _ = validate_xml_file("valid_Avoir_FR_type380_minimum_factur-x.xml")
    assert status(root) == "invalid"


def test_corrected_attribute_based_xmp_xml():
    _, root, _ = validate_xml_file("attributeBasedXMP_zugferd_2p0_EN16931_Einfach_corrected.xml")
    assert status(root) == "valid"


def test_zre_test_zugferd_invalid():
    _, root, _ = validate_xml_file("validZREtestZugferd.xml")
    assert status(root) == "invalid"


def test_invalid_root():
    _, root, _ = validate_xml_file("invalidV2Root.xml")
    assert status(root) == "invalid"


def test_zf1():
    _, root, _ = validate_xml_file("validV1.xml")
    assert status(root) == "valid"
    _, root, _ = validate_xml_file("invalidV1ExtraTags.xml")
    assert status(root) == "invalid"
    _, root, report = validate_xml_file("invalidV1TooMinimal.xml")
    assert '<error type="26"' in report


def test_xrechnung_cii_with_peppol_violation_is_valid():
    _, root, _ = validate_xml_file("CII_XRechnung_with_Peppol_violation.xml")
    assert status(root) == "valid"


def test_xrechnung_v2():
    _, root, _ = validate_xml_file("validXRv2.xml")
    assert status(root) == "valid"
    _, root, _ = validate_xml_file("invalidXRv2.xml")
    assert status(root) == "invalid"


def test_xrechnung_schema_v2_invalid():
    _, root, _ = validate_xml_file("invalidXRSchemav2.xml")
    assert status(root) == "invalid"


def test_string_content_with_bom():
    with open(resource("validXRv2.xml"), "r", encoding="utf-8") as f:
        xml = f.read()
    ctx = ValidationContext(None)
    xv = XMLValidator(ctx)
    xv.set_string_content("\ufeff" + xml)
    xv.validate()
    assert ctx.is_valid()


def test_filename_from_validation_context():
    ctx = ValidationContext(None)
    ctx.set_filename(resource("validXRv2.xml"))
    xv = XMLValidator(ctx)
    xv.validate()
    assert ctx.is_valid()


def test_arithmetics():
    _, root, _ = validate_xml_file("invalidArithmetics.xml")
    assert status(root) == "valid"
    assert count(root, "//warning") == 4
    assert count(root, '//warning[contains(text(),"Arithmetical issue")]') == 1


def test_disable_arithmetic_check():
    _, root, _ = validate_xml_file("invalidArithmetics.xml", disable_arithmetic_check=True)
    assert status(root) == "valid"
    assert count(root, "//warning") < 4
    assert count(root, '//warning[contains(text(),"Arithmetical issue")]') == 0


def test_xrechnung_ubl():
    _, root, _ = validate_xml_file("01.01a-INVOICE_ubl.xml")
    assert status(root) == "valid"


def test_xrechnung_uncefact():
    # With the Factur-X EN16931 XSD check (default) the file is invalid,
    # without it valid (XMLValidatorTest.testXRechnungUncefact).
    _, root, _ = validate_xml_file("01.01a-INVOICE_uncefact.xml")
    assert status(root) == "invalid"

    xv = XMLValidator(ValidationContext(None))
    xv.set_filename(resource("01.01a-INVOICE_uncefact.xml"))
    xv.disable_xrechnung_xsd_validation = True
    xv.validate()
    assert status(report_root("<validation>" + xv.get_xml_result() + "</validation>")) == "valid"


def test_french_schematron():
    _, root, _ = validate_xml_file("validV2FR.xml")
    assert count(root, "//error") == 0
    assert count(root, "//warning") == 0
    assert status(root) == "valid"


def test_ubl():
    _, root, _ = validate_xml_file("EN16931_Einfach.ubl.xml")
    assert status(root) == "valid"
    _, root, _ = validate_xml_file("ubl-tc434-creditnote1.xml")
    assert status(root) == "valid"


def test_br_dec_23_regression():
    _, root, _ = validate_xml_file("invalidXRV30_BR-DEC-23.xml")
    assert status(root) == "invalid"
    assert count(root, "//error[contains(text(),'BR-DEC-23')]") >= 1


def test_sub_invoice_line_hierarchy():
    _, root, _ = validate_xml_file("invalidSubInvoiceLineHierarchy.xml")
    assert count(root, "//warning") >= 1
    _, root, _ = validate_xml_file("X03_01_Abschlagsrechnung_SubInvoiceLine_u_LV_Nr.xml")
    assert count(root, "//warning") == 0


def test_rounding_difference_is_in_tolerance():
    _, root, _ = validate_xml_file("roundingDifferenceIsInTolerance.xml")
    assert count(root, "//warning") == 1
    assert status(root) == "valid"


def test_recalc():
    # the arithmetic check, and PEPPOL-EN16931-R120 of the XRechnung 3 schematron for the same line
    _, root, _ = validate_xml_file("XRechnung_internalRecalcBug.xml")
    assert status(root) == "valid"
    assert count(root, "//warning") == 2


def test_vat_o():
    _, root, _ = validate_xml_file("valid_with_VAT_O.xml")
    assert status(root) == "valid"
    assert count(root, "//warning") == 1


def test_successful_reports_use_their_svrl_flag():
    ctx = ValidationContext(None)
    XMLValidator(ctx).validate_schematron("<invoice><unused/><legacy/></invoice>",
                                          resource("svrl-findings.xslt"), 24, ESeverity.error)
    assert ctx.is_valid(), "A warning report must not invalidate the document"
    assert len(ctx.get_results()) == 1, "An unflagged legacy report is no finding"
    warning = ctx.get_results()[0]
    assert warning.severity == ESeverity.warning
    assert warning.id == "FX-SCH-R-000001"
    assert warning.location == "/invoice/unused"
    assert "marked as not used" in warning.message

    ctx = ValidationContext(None)
    XMLValidator(ctx).validate_schematron("<invoice><forbidden/></invoice>",
                                          resource("svrl-findings.xslt"), 24, ESeverity.error)
    assert not ctx.is_valid(), "A fatal report must invalidate the document"
    assert ctx.get_results()[0].severity == ESeverity.error
    assert ctx.get_results()[0].id == "FX-SCH-R-000002"


def test_finding_without_id_does_not_inherit_the_previous_id():
    ctx = ValidationContext(None)
    XMLValidator(ctx).validate_schematron("<invoice><mixed/></invoice>",
                                          resource("svrl-findings.xslt"), 24, ESeverity.error)
    results = ctx.get_results()
    assert len(results) == 2
    assert results[0].id == "BR-01"
    assert results[0].severity == ESeverity.error, "An unflagged failed assertion remains an error"
    assert results[1].id == ""
    assert "[ID BR-01]" not in results[1].message
    assert results[1].severity == ESeverity.warning


def test_cii_after_ubl_with_cleared_context():
    _, expected, _ = validate_xml_file("invalidXRV30.xml")

    ctx = ValidationContext(None)
    xv = XMLValidator(ctx)
    xv.set_filename(resource("xrechnung-ubl.xml"))
    xv.validate()
    ctx.clear()
    xv.set_filename(resource("invalidXRV30.xml"))
    try:
        xv.validate()
    except Exception:  # noqa: BLE001
        pass
    from conftest import report_root

    actual = report_root("<validation>" + xv.get_xml_result() + "</validation>")
    assert count(expected, "//error") == 4
    assert count(actual, "//error") == 4
    assert status(actual) == "invalid"


# (not in the Java tests) EN16931 1.3.17 rejected the prefix EL, see "artifact_patches" in upstream.json
@pytest.mark.parametrize("name", ["validXRV30.xml", "validV2.xml", "01.01a-INVOICE_ubl.xml", "EN16931_Einfach.ubl.xml"])
@pytest.mark.parametrize("prefix, valid", [("DE", True), ("EL", True), ("GR", True), ("XI", True), ("QQ", False)])
def test_vat_identifier_prefix(name, prefix, valid):
    with open(resource(name), "r", encoding="utf-8") as f:
        xml = f.read()
    pattern = (r'(<ram:ID schemeID="VA">)[^<]*' if "CrossIndustryInvoice" in xml
               else r"(<cac:PartyTaxScheme>\s*<cbc:CompanyID[^>]*>)[^<]*")
    xml, replaced = re.subn(pattern, r"\g<1>%s123456789" % prefix, xml)
    assert replaced
    xv = XMLValidator(ValidationContext(None))
    xv.set_string_content(xml)
    xv.validate()
    root = report_root("<validation>%s</validation>" % xv.get_xml_result())
    assert bool(root.xpath("//error[contains(., 'BR-CO-09')]")) != valid
    assert status(root) == ("valid" if valid else "invalid")
