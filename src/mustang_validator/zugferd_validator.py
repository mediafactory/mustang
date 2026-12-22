"""Port of ``org.mustangproject.validator.ZUGFeRDValidator``: a ZUGFeRD validator consists
of a PDF/A and an XML validator and produces the XML validation report."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from datetime import datetime
from typing import BinaryIO, List, Optional, Union

from lxml import etree

from .context import ValidationContext
from .model import EPart, ESeverity, IrrecoverableValidationError, ValidationResultItem
from .pdf_validator import PDFValidator
from .xml_validator import XMLValidator
from .xmltools import encode_xml, parse_xml, remove_bom

LOGGER = logging.getLogger(__name__)


class ZUGFeRDValidator:
    def __init__(self, verapdf: Optional[str] = "auto"):
        """
        :param verapdf: path of the veraPDF executable, ``"auto"`` to look it up
            (``MUSTANG_VERAPDF`` or ``verapdf`` on the PATH), ``None`` to skip PDF/A validation
        """
        self.context = ValidationContext(LOGGER)
        self.verapdf = verapdf
        self.sha1_checksum: Optional[str] = None
        self.pdf_validity = False
        self.display_xml_validation_output = False
        self.start_time = 0.0
        self.options_recognized = False
        self._disable_notices = False
        self._disable_arithmetic_check = False
        self._use_pdf_validity_for_complete_validity = False
        self._fail_on_warnings = False
        self.signature: Optional[str] = None
        self._was_completely_valid = False
        self.log_append: Optional[str] = None

    # options ----------------------------------------------------------------
    def disable_notices(self) -> None:
        """Don't report notices."""
        self._disable_notices = True

    def disable_arithmetic_check(self) -> None:
        """Don't perform the arithmetic recalculation check."""
        self._disable_arithmetic_check = True

    def enable_use_of_pdf_validity_for_complete_validity(self) -> None:
        """Let the PDF validity count for the overall result as well, i.e. for
        :meth:`was_completely_valid` and the last ``<summary>`` of the report.

        Without it the overall result is the one of the XML part only, even if the PDF
        part is invalid, e.g. because of "Not a PDF/A-3". (In Java the option changes
        ``wasCompletelyValid()`` but not the report.)
        """
        self._use_pdf_validity_for_complete_validity = True

    def enable_fail_on_warnings(self) -> None:
        """Treat warnings like errors."""
        self._fail_on_warnings = True

    def set_log_append(self, text: str) -> None:
        self.log_append = text

    # results ----------------------------------------------------------------
    def has_options_error(self) -> bool:
        """True if no PDF or XML file could be recognized, e.g. because the file does not exist."""
        return not self.options_recognized

    def was_completely_valid(self) -> bool:
        """True if the XML (and, if enabled, the PDF) contained no errors;
        always the same as the status of the last ``<summary>`` of the report."""
        return self._was_completely_valid

    def get_pdf_validity(self) -> bool:
        return self.pdf_validity

    def get_context(self) -> ValidationContext:
        return self.context

    # entry points -----------------------------------------------------------
    def validate(self, source: Union[str, os.PathLike, bytes, BinaryIO, None], filename: Optional[str] = None) -> str:
        """Validate a PDF or XML file and return the XML validation report.

        :param source: a file name, the file content as ``bytes`` or a binary stream
            (which is read completely)
        :param filename: the file name to show in the report, required for bytes and streams
        """
        if source is None:
            return self._internal_validate("", None)
        if isinstance(source, (bytes, bytearray)):
            return self._internal_validate(filename or "", bytes(source))
        if hasattr(source, "read"):
            try:
                content = source.read()
            finally:
                try:
                    source.close()
                except Exception:  # noqa: BLE001
                    pass
            return self._internal_validate(filename or "", content)
        path = os.fspath(source)
        name = os.path.basename(path)
        if os.path.isfile(path):
            with open(path, "rb") as f:
                content = f.read()
        else:
            content = None  # non-existing or directory
        return self._internal_validate(filename or name, content)

    def _internal_validate(self, context_filename: str, content: Optional[bytes]) -> str:
        ctx = self.context
        # forget the previous file: a reused validator has to give the same result as a new one
        ctx.reset()
        if self._fail_on_warnings:
            ctx.set_fail_on_warnings(True)
        self.pdf_validity = False
        self.display_xml_validation_output = False
        self.options_recognized = False
        self.signature = None
        self.sha1_checksum = None
        result: List[str] = []
        self.start_time = time.time()
        ctx.set_filename(context_filename)
        result.append(
            '<validation filename="%s" datetime="%s">'
            % (encode_xml(context_filename), datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        )
        is_pdf = False
        try:
            if not context_filename:
                self.options_recognized = False
                ctx.add_result_item(
                    ValidationResultItem(ESeverity.fatal, "Filename not specified").set_section(10).set_part(EPart.pdf)
                )
            pdfv = PDFValidator(ctx, verapdf=self.verapdf)
            if content is None:
                ctx.add_result_item(
                    ValidationResultItem(ESeverity.fatal, "File not found").set_section(1).set_part(EPart.pdf)
                )
            elif len(content) < 32:
                # with less than 32 bytes it can not even be a proper XML file
                ctx.add_result_item(
                    ValidationResultItem(ESeverity.fatal, "File too small").set_section(5).set_part(EPart.pdf)
                )
            else:
                xv = XMLValidator(ctx)
                if self._disable_notices:
                    xv.disable_notices()
                if self._disable_arithmetic_check:
                    xv.disable_arithmetic_check()
                is_pdf = content.startswith(b"%PDF")
                if is_pdf:
                    pdfv.set_filename_and_contents(context_filename, content)
                    ctx.set_has_pdf()
                    self.options_recognized = True
                    result.append("<pdf>")
                    try:
                        pdfv.validate()
                        self.sha1_checksum = _sha1(content)
                        self._get_pdf_validation_results(result, pdfv, xv)
                    except IrrecoverableValidationError as e:
                        LOGGER.info("%s", e)
                    result.append("</pdf>\n")
                    ctx.clear_custom_xml()
                else:
                    xml_as_string = None
                    try:
                        content = remove_bom(content)
                        xml_as_string = content.decode("utf-8", errors="replace")
                        parse_xml(xml_as_string)
                        is_xml = True
                    except Exception:  # noqa: BLE001 - probably no XML file
                        LOGGER.info("No XML part provided")
                        is_xml = False
                    if is_xml:
                        self.pdf_validity = True
                        self.options_recognized = True
                        xv.set_string_content(xml_as_string)
                        xv.set_autoload(False)
                        xv.set_filename(context_filename)
                        self.sha1_checksum = _sha1(content)
                        self.display_xml_validation_output = True
                    else:
                        self.options_recognized = False
                        ctx.add_result_item(
                            ValidationResultItem(
                                ESeverity.exception,
                                "File does not look like PDF nor XML (contains neither %PDF nor <?xml)",
                            ).set_section(8)
                        )
                if self.options_recognized and self.display_xml_validation_output:
                    result.append("<xml>")
                    try:
                        xv.validate()
                    except IrrecoverableValidationError as e:
                        LOGGER.error("XML validation threw an exception: %s", e)
                    result.append(xv.get_xml_result())
                    result.append("</xml>")
                    ctx.clear_custom_xml()
        except (IrrecoverableValidationError, OSError) as e:
            LOGGER.info("%s", e)
            ctx.set_invalid()
        finally:
            xml_validity = ctx.is_valid()
            if self._use_pdf_validity_for_complete_validity and not self.pdf_validity:
                ctx.set_invalid()  # the overall summary has to match was_completely_valid()
            self._was_completely_valid = ctx.is_valid()
            result.append(ctx.get_xml_result())
            result.append("</validation>")
        return self._format_output("".join(result), is_pdf, xml_validity)

    def _get_pdf_validation_results(self, result: List[str], pdfv: PDFValidator, xv: XMLValidator) -> None:
        result.append(pdfv.get_xml_result())
        self.pdf_validity = self.context.is_valid()
        self.signature = self.context.get_signature()
        self.context.clear()  # sets valid to true again
        raw_xml = pdfv.get_raw_xml()
        if raw_xml is not None:
            xv.set_string_content(raw_xml)
            self.display_xml_validation_output = True
        else:
            self.context.add_result_item(
                ValidationResultItem(ESeverity.exception, "XML could not be extracted").set_section(17)
            )

    def _format_output(self, report: str, is_pdf: bool, xml_validity: bool) -> str:
        duration = int((time.time() - self.start_time) * 1000)
        pdf_result = "absent" if not is_pdf else ("valid" if self.pdf_validity else "invalid")
        LOGGER.info(
            "Parsed PDF:%s XML:%s Signature:%s Checksum:%s Profile:%s Version:%s Took:%dms Errors:[%s] ErrorIDs: [%s]%s",
            pdf_result,
            "valid" if xml_validity else "invalid",
            self.signature,
            self.sha1_checksum,
            self.context.get_profile(),
            self.context.get_generation(),
            duration,
            self.context.get_csv_result(),
            self.context.get_csv_id_result(),
            self.log_append or "",
        )
        return pretty_print(report)


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest().upper()


def pretty_print(report: str) -> str:
    """Pretty print the report like dom4j's ``OutputFormat.createPrettyPrint()``:
    two spaces indentation, whitespace in texts normalized."""
    parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False, no_network=True, huge_tree=True)
    try:
        root = etree.fromstring(report.encode("utf-8"), parser)
    except etree.XMLSyntaxError as e:
        LOGGER.error("could not format the report: %s", e)
        return report
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if element.text is not None:
            element.text = " ".join(element.text.split()) or None
        if element.tail is not None:
            element.tail = " ".join(element.tail.split()) or None
    body = etree.tostring(root, pretty_print=True, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n\n' + body
