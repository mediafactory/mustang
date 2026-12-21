"""Port of ``org.mustangproject.validator.XMLValidator``.

Validator for the XML part of a Factur-X/ZUGFeRD or Order-X file, or of a standalone
CII or UBL XML file (including XRechnung). Checks XML schema, Schematron rules and,
unless disabled, the arithmetics of the invoice.
"""

from __future__ import annotations

import logging
import time
import traceback
from typing import Optional

from . import __version__
from .arithmetic import CalculationArithmeticError, parse_invoice, check_payable_total, sub_invoice_line_mismatches
from .context import ValidationContext
from .model import EPart, ESeverity, IrrecoverableValidationError, ValidationResultItem
from .schematron import InvalidSchematronError, SchematronError, apply_schematron
from .validator import Validator
from .xmltools import encode_xml, local_name, parse_xml, remove_bom

LOGGER = logging.getLogger(__name__)

#: resource directory (below schema/, schematron/ and xslt/) of the current ZUGFeRD/Factur-X version
CURRENT_ZF_VERSION_DIR = "ZF_260"

ZUGFERD_1_XSLT = "/xslt/ZUGFeRD_1p0.xslt"
EN16931_UBL_SCHEMATRON = "/xslt/en16931schematron/EN16931-UBL-validation.xslt"
EN16931_CII_SCHEMATRON = "/xslt/en16931schematron/EN16931-CII-validation.xslt"
OX10_COMFORT_XSLT = "/xslt/OX_10/comfort/SCRDMCCBDACIOMessageStructure_100pD20B_COMFORT.xslt"
BYTE_ORDER_MARK = "\ufeff"

VALID_ZF1_PROFILES = (
    "urn:ferd:CrossIndustryDocument:invoice:1p0:basic",
    "urn:ferd:CrossIndustryDocument:invoice:1p0:comfort",
    "urn:ferd:CrossIndustryDocument:invoice:1p0:extended",
)
VALID_ZF2_PROFILES = (
    "urn:factur-x.eu:1p0:minimum",
    "urn:zugferd.de:2p0:minimum",
    "urn:factur-x.eu:1p0:basicwl",
    "urn:zugferd.de:2p0:basicwl",
    "urn:cen.eu:en16931:2017#compliant#urn:factur-x.eu:1p0:basic",
    "urn:cen.eu:en16931:2017#compliant#urn:zugferd.de:2p0:basic",
    "urn:cen.eu:en16931:2017",
    "urn:cen.eu:en16931:2017#conformant#urn:factur-x.eu:1p0:extended",
    "urn:cen.eu:en16931:2017#conformant#urn:zugferd.de:2p0:extended",
)
VALID_OX_PROFILES = (
    "urn:order-x.eu:1p0:basic",
    "urn:order-x.eu:1p0:comfort",
    "urn:order-x.eu:1p0:extended",
)
SUPPORTED_XR_UBL_VERSIONS = ("12", "20", "21", "22", "23", "30")

_XP_PROFILE = (
    '(//*[local-name()="GuidelineSpecifiedDocumentContextParameter"]/*[local-name()="ID"])/text()'
    '|//*[local-name()="CustomizationID"]/text()'
)
_XP_SELLER_COUNTRY = (
    "string(//*[local-name() = 'CrossIndustryInvoice']//*[local-name() = 'SupplyChainTradeTransaction']"
    "//*[local-name() = 'ApplicableHeaderTradeAgreement']//*[local-name() = 'SellerTradeParty']"
    "//*[local-name() = 'PostalTradeAddress']/*[local-name() = 'CountryID']/text())"
)
_XP_BUYER_COUNTRY = (
    "string(//*[local-name() = 'CrossIndustryInvoice']//*[local-name() = 'SupplyChainTradeTransaction']"
    "//*[local-name() = 'ApplicableHeaderTradeAgreement']//*[local-name() = 'BuyerTradeParty']"
    "//*[local-name() = 'PostalTradeAddress']/*[local-name() = 'CountryID']/text())"
)


class MissingProfileError(Exception):
    """The document has no guideline ID; the Java code fails with a NullPointerException there."""

    def __init__(self):
        super().__init__(
            "No profile found: neither GuidelineSpecifiedDocumentContextParameter/ID nor CustomizationID is present"
        )


def matches_uri(uri1: Optional[str], uri2: Optional[str]) -> bool:
    """Whether the guideline ID uri1 is uri2 or a refinement of it (uri2 followed by ``#...``)."""
    return uri1 is not None and uri2 is not None and (uri1 == uri2 or uri1.startswith(uri2 + "#"))


class XMLValidator(Validator):
    def __init__(self, ctx: ValidationContext):
        super().__init__(ctx)
        #: the XML to validate, without a leading byte order mark
        self.zf_xml = ""
        #: the file the XML has been read from, empty if the content has been set directly
        self.filename = ""
        self.fired_rules = 0
        self.failed_rules = 0
        self._disable_notices = False
        self._disable_arithmetic_check = False
        self.disable_xrechnung_xsd_validation = False
        self._content_set = False

    # configuration ----------------------------------------------------------
    def set_filename(self, name: str) -> None:
        """Set the source file and, if autoload is enabled, read its content.

        :raises IrrecoverableValidationError: if the file can not be read
        """
        self.filename = name
        if self.autoload:
            try:
                with open(self.filename, "rb") as f:
                    self.zf_xml = remove_bom(f.read()).decode("utf-8", errors="replace")
            except OSError as e:
                self.context.add_result_item(
                    ValidationResultItem(ESeverity.exception, str(e))
                    .set_section(9)
                    .set_part(EPart.fx)
                    .set_stacktrace(traceback.format_exc())
                )

    def set_string_content(self, xml: Optional[str]) -> None:
        """Set the XML content directly; a leading byte order mark is removed."""
        self._content_set = True
        if xml is not None and xml.startswith(BYTE_ORDER_MARK):
            self.zf_xml = xml[1:]
        else:
            self.zf_xml = xml if xml is not None else ""

    def disable_notices(self) -> None:
        """Don't report notices, i.e. skip the XRechnung check that is otherwise run on
        BASIC and EN16931 invoices only to report notices."""
        self._disable_notices = True

    def disable_arithmetic_check(self) -> None:
        """Don't recalculate the invoice during validation."""
        self._disable_arithmetic_check = True

    matches_uri = staticmethod(matches_uri)

    # validation -------------------------------------------------------------
    def validate(self) -> None:
        """Detect format and profile, then check XML schema, Schematron and arithmetics.

        :raises IrrecoverableValidationError: if a fatal error or an exception is reported
        """
        start = time.time()
        self.fired_rules = 0
        self.failed_rules = 0

        if not self._content_set and not self.filename and self.context.get_filename():
            # fall back to the filename set in the context, unless content was given (#967)
            self.set_filename(self.context.get_filename())

        if not self.zf_xml:
            self.context.add_result_item(
                ValidationResultItem(
                    ESeverity.exception,
                    "XML data not found in " + self.filename
                    + ": did you specify a pdf or xml file and does the xml file contain an embedded XML file?",
                ).set_section(3)
            )
        else:
            try:
                self._validate_content()
            except IrrecoverableValidationError:
                raise
            except Exception as e:  # noqa: BLE001 - reported like in Java
                self.context.add_result_item(
                    ValidationResultItem(ESeverity.exception, str(e) or type(e).__name__)
                    .set_section(22)
                    .set_part(EPart.fx)
                    .set_stacktrace(traceback.format_exc())
                )
        end = time.time()
        self.context.add_custom_xml(self._get_info_xml(end, start))

    def _validate_content(self) -> None:
        ctx = self.context
        xrechnung_severity = ESeverity.notice
        xml_bytes = self.zf_xml.encode("utf-8")

        doc = parse_xml(self.zf_xml)
        root = doc.getroot()

        for text in doc.xpath(_XP_PROFILE):
            ctx.set_profile(str(text))

        def profile() -> str:
            p = ctx.get_profile()
            if p is None:
                raise MissingProfileError()
            return p

        is_order_x = is_minimum = is_basic = is_basic_wl = is_en16931 = False
        is_extended = is_extended_fr = is_xrechnung = False
        current_xp_z12_version_dir = "XP_Z12_014"
        main_section = 4
        xslt_filename: Optional[str] = None
        run_french_cii_schematron = False

        root_name = local_name(root)
        root_lower = root_name.lower()

        if root_lower == "scrdmccbdaciomessagestructure":  # Order-X
            ctx.set_generation("1")
            ctx.set_format("CII")
            is_order_x = True
            is_basic = "basic" in profile()
            is_en16931 = "comfort" in profile()
            self.validate_schema(xml_bytes, "OX_10/comfort/SCRDMCCBDACIOMessageStructure_100pD20B.xsd", 99, EPart.ox)
            xslt_filename = OX10_COMFORT_XSLT

        elif root_lower == "crossindustryinvoice":  # ZUGFeRD 2 / Factur-X
            ctx.set_generation("2")
            ctx.set_format("CII")
            seller_country = str(doc.xpath(_XP_SELLER_COUNTRY)).strip()
            buyer_country = str(doc.xpath(_XP_BUYER_COUNTRY)).strip()
            run_french_cii_schematron = seller_country.upper() == "FR" and buyer_country.upper() == "FR"

            p = profile()
            is_minimum = "minimum" in p
            is_basic = "basic" in p
            is_basic_wl = "basicwl" in p
            if is_basic_wl:
                is_basic = False  # basicwl also contains the string basic
            is_en16931 = any(
                matches_uri(p, known)
                for known in ("urn:cen.eu:en16931:2017:compliant:factur-x.eu:1p0:en16931", "urn:cen.eu:en16931:2017")
            )
            is_extended = "extended" in p
            is_extended_fr = "extended-ctc-fr" in p
            is_xrechnung = "xrechnung" in p
            if is_extended or is_xrechnung:
                # e.g. urn:cen.eu:en16931:2017#conformant#urn:zugferd.de:2p0:extended contains en16931
                is_en16931 = False

            zf = CURRENT_ZF_VERSION_DIR
            if is_minimum:
                self.validate_schema(xml_bytes, zf + "/MINIMUM/Factur-X_MINIMUM.xsd", 18, EPart.fx)
                xslt_filename = "/xslt/" + zf + "/FACTUR-X_MINIMUM.xslt"
            elif is_basic_wl:
                self.validate_schema(xml_bytes, zf + "/BASIC-WL/Factur-X_BASICWL.xsd", 18, EPart.fx)
                xslt_filename = "/xslt/" + zf + "/FACTUR-X_BASIC-WL.xslt"
            elif is_basic:
                self.validate_schema(xml_bytes, zf + "/BASIC/Factur-X_BASIC.xsd", 18, EPart.fx)
                xslt_filename = "/xslt/" + zf + "/FACTUR-X_BASIC.xslt"
            elif is_en16931:
                self.validate_schema(xml_bytes, zf + "/EN16931/Factur-X_EN16931.xsd", 18, EPart.fx)
                xslt_filename = "/xslt/" + zf + "/FACTUR-X_EN16931.xslt"
            elif is_xrechnung:
                # validated against the XRechnung Schematron below; an XRechnung is an EN16931
                # subset, so the EN16931 schema has to pass as well
                if not self.disable_xrechnung_xsd_validation:
                    self.validate_schema(xml_bytes, zf + "/EN16931/Factur-X_EN16931.xsd", 18, EPart.fx)
                xrechnung_severity = ESeverity.error
            elif is_extended:
                self.validate_schema(xml_bytes, zf + "/EXTENDED/Factur-X_EXTENDED.xsd", 18, EPart.fx)
                if is_extended_fr:
                    xslt_filename = "/xslt/" + current_xp_z12_version_dir + "/EXTENDED-CTC-FR-CII_V1.4.04.xslt"
                else:
                    xslt_filename = "/xslt/" + zf + "/FACTUR-X_EXTENDED.xslt"

        elif root_lower in ("invoice", "creditnote"):  # UBL
            ctx.set_generation("2")
            ctx.set_format("UBL")
            p = profile()
            is_xrechnung = "xrechnung" in p
            self.validate_schema(xml_bytes, "UBL_21/maindoc/UBL-" + root_name + "-2.1.xsd", 18, EPart.fx)
            xslt_filename = EN16931_UBL_SCHEMATRON
            main_section = 24
            if is_xrechnung:
                self.validate_schematron(self.zf_xml, xslt_filename, 24, ESeverity.error)
                xr_version = p[-3:].replace(".", "")
                if xr_version not in SUPPORTED_XR_UBL_VERSIONS:
                    raise ValueError("Unsupported XR version")
                # from XRechnung 3 on the published XSLT (.xsl) is used, older versions are compiled (.xslt)
                xslt_filename = "/xslt/XR_" + xr_version + (
                    "/XRechnung-UBL-validation.xsl" if xr_version == "30" else "/XRechnung-UBL-validation.xslt"
                )
                xrechnung_severity = ESeverity.error
                main_section = 27

        elif root_lower == "crossindustrydocument":  # ZUGFeRD 1
            ctx.set_generation("1")
            ctx.set_format("CII")
            if not any(matches_uri(ctx.get_profile(), known) for known in VALID_ZF1_PROFILES):
                self._add_unsupported_profile_result_item()
            self.validate_schema(xml_bytes, "ZF_10/ZUGFeRD1p0.xsd", 18, EPart.fx)
            xslt_filename = ZUGFERD_1_XSLT

        else:
            ctx.add_result_item(
                ValidationResultItem(ESeverity.fatal, "Unsupported root element").set_section(3).set_part(EPart.fx)
            )

        if ctx.get_format() == "CII":
            current = ctx.get_profile()
            if ctx.get_generation() == "2":
                if not any(matches_uri(current, known) for known in VALID_ZF2_PROFILES):
                    self._add_unsupported_profile_result_item()
            elif is_order_x:
                if not any(matches_uri(current, known) for known in VALID_OX_PROFILES):
                    self._add_unsupported_profile_result_item()
            elif not any(matches_uri(current, known) for known in VALID_ZF1_PROFILES):
                self._add_unsupported_profile_result_item()
        elif ctx.has_pdf():
            # no CII, has to be UBL
            ctx.add_result_item(
                ValidationResultItem(
                    ESeverity.error, "Factur-X/ZUGFeRD and Order-X are always strictly CII only, no UBL allowed."
                )
                .set_section(17)
                .set_part(EPart.fx)
            )

        if xslt_filename is not None:
            # main schematron validation
            self.validate_schematron(self.zf_xml, xslt_filename, main_section, ESeverity.error)
            if is_extended_fr and run_french_cii_schematron:
                xslt_fr = "/xslt/" + current_xp_z12_version_dir + "/BR-FR-Flux2-Schematron-CII_V1.4.04.xslt"
                self.validate_schematron(self.zf_xml, xslt_fr, main_section, ESeverity.error)

        if ctx.get_format() == "CII" and ctx.get_generation() == "2":
            if is_xrechnung or is_basic or is_en16931:
                self.validate_schematron(self.zf_xml, EN16931_CII_SCHEMATRON, 24, ESeverity.error)
                # potentially (basic or EN) or definitely (XRechnung) validate against XRechnung
                if not self._disable_notices or xrechnung_severity != ESeverity.notice:
                    self.validate_xr(self.zf_xml, xrechnung_severity)

        if not self._disable_arithmetic_check:
            self._check_arithmetics(doc)

    def _add_unsupported_profile_result_item(self) -> None:
        profile = self.context.get_profile()
        self.context.add_result_item(
            ValidationResultItem(ESeverity.error, "Unsupported profile type %s" % ("null" if profile is None else profile))
            .set_section(25)
            .set_part(EPart.fx)
        )

    def _get_info_xml(self, end: float, start: float) -> str:
        generation = self.context.get_generation() or "invalid"
        profile = self.context.get_profile()
        profile_xml = encode_xml(profile) if profile is not None else "invalid"
        return (
            "<info>"
            "<version>%s</version>"
            "<profile>%s</profile>"
            '<validator version="%s"></validator>'
            "<rules><fired>%d</fired><failed>%d</failed></rules>"
            '<duration unit="ms">%d</duration>'
            "</info>"
        ) % (generation, profile_xml, __version__, self.fired_rules, self.failed_rules, int((end - start) * 1000))

    def _check_arithmetics(self, doc) -> None:
        """Recalculate the invoice; arithmetic problems and inconsistent sub invoice line totals
        are reported as warnings (section 10)."""
        invoice = parse_invoice(doc)
        try:
            check_payable_total(invoice)
            mismatches = sub_invoice_line_mismatches(invoice)
        except CalculationArithmeticError as e:
            self.context.add_result_item(
                ValidationResultItem(ESeverity.warning, "Arithmetical issue:" + str(e)).set_section(10)
            )
            return
        for message in mismatches:
            self.context.add_result_item(ValidationResultItem(ESeverity.warning, message).set_section(10))

    def validate_xr(self, xml: str, error_impact: ESeverity) -> None:
        """Validate a CII XML against the XRechnung Schematron. The version is taken from the
        ``xrechnung_x.y`` guideline ID; anything else is checked against XRechnung 3.

        :param error_impact: notice for e.g. EN16931 invoices which should only be hinted at
            XRechnung issues
        """
        if ":xrechnung_1." in xml:
            xslt = "/xslt/XR_12/XRechnung-CII-validation.xslt"
        elif ":xrechnung_2.0" in xml:
            xslt = "/xslt/XR_20/XRechnung-CII-validation.xslt"
        elif ":xrechnung_2.1" in xml:
            xslt = "/xslt/XR_21/XRechnung-CII-validation.xslt"
        elif ":xrechnung_2.2" in xml:
            xslt = "/xslt/XR_22/XRechnung-CII-validation.xslt"
        elif ":xrechnung_2.3" in xml:
            xslt = "/xslt/XR_23/XRechnung-CII-validation.xslt"
        else:  # default, also run on EN16931 files to generate notices
            xslt = "/xslt/XR_30/XRechnung-CII-validation.xsl"
        self.validate_schematron(xml, xslt, 27, error_impact)

    def validate_schematron(self, xml: str, xslt_filename: str, section: int, default_severity: ESeverity) -> None:
        """Validate with an XSLT compiled from a Schematron. Failed asserts and flagged
        successful reports are added to the context.

        :param default_severity: notice to report all findings as notices only; otherwise the
            SVRL flag decides: warning -> warning, information -> notice, anything else
            (including no flag) -> error
        :raises IrrecoverableValidationError: if the Schematron can not be applied
        :raises InvalidSchematronError: if the XSLT file is not a valid Schematron
        """
        fired_this_run = 0
        try:
            svrl = apply_schematron(xml, xslt_filename)
        except InvalidSchematronError:
            raise
        except SchematronError as e:
            # report it, otherwise the XML would still count as valid
            self.context.add_result_item(
                ValidationResultItem(ESeverity.exception, str(e)).set_section(section).set_part(EPart.fx)
            )
            raise IrrecoverableValidationError(str(e))

        findings = svrl.xpath("//*[local-name() = 'failed-assert' or local-name() = 'successful-report']")
        for node in findings:
            successful_report = local_name(node) == "successful-report"
            flag = node.get("flag")
            if successful_report and flag is None:
                # older stylesheets (e.g. ZUGFeRD 1.0 and 2.0) emit unflagged reports for
                # components not used in a profile; they were never findings
                continue
            rule_id = node.get("id", "")
            rule_id_str = "[ID %s] " % rule_id if node.get("id") is not None else ""
            test = node.get("test", "")
            location = node.get("location", "")

            if default_severity == ESeverity.notice:
                severity = default_severity
            elif flag == "warning":
                severity = ESeverity.warning  # XRechnung issues warnings with flag=warning
            elif flag == "information":
                severity = ESeverity.notice
            else:
                # fatal, error and a missing flag invalidate the document
                severity = ESeverity.error

            text = ""
            for child in node:
                if isinstance(child.tag, str) and local_name(child) == "text":
                    text = "".join(child.itertext())

            LOGGER.info("%s %s", "SuccessfulReport" if successful_report else "FailedAssert", text)
            self.context.add_result_item(
                ValidationResultItem(severity, "%s (%sfrom %s)" % (text, rule_id_str, xslt_filename))
                .set_location(location)
                .set_criterion(test)
                .set_section(section)
                .set_id(rule_id)
                .set_part(EPart.fx)
            )
            self.failed_rules += 1

        fired_this_run = len(svrl.xpath("//*[local-name() = 'fired-rule']"))
        self.fired_rules += fired_this_run

        if fired_this_run == 0:
            self.context.add_result_item(
                ValidationResultItem(ESeverity.error, "No rules matched, XML too minimal?")
                .set_section(26)
                .set_part(EPart.fx)
            )

    def get_fired_rules(self) -> int:
        return self.fired_rules

    def get_failed_rules(self) -> int:
        return self.failed_rules
