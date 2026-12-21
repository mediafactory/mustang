"""Port of ``org.mustangproject.validator.ValidationContext``: the list of findings,
and some recognized metadata, of a file in validation."""

from __future__ import annotations

import logging
from typing import List, Optional

from .model import ESeverity, IrrecoverableValidationError, ValidationResultItem


class ValidationContext:
    def __init__(self, logger: Optional[logging.Logger] = None):
        self.logger = logger
        self.results: List[ValidationResultItem] = []
        self.custom_xml = ""
        self._format = "CII"  # CII or UBL
        self._generation: Optional[str] = None  # "1" = ZUGFeRD 1, "2" = ZUGFeRD 2/Factur-X/XRechnung/UBL
        self._profile: Optional[str] = None
        self._signature: Optional[str] = None
        self._is_valid = True
        self._fail_on_warnings = False
        self._has_pdf = False
        self._filename: Optional[str] = None

    # PDF flag ---------------------------------------------------------------
    def set_has_pdf(self) -> None:
        self._has_pdf = True

    def has_pdf(self) -> bool:
        return self._has_pdf

    # findings ---------------------------------------------------------------
    def add_result_item(self, vr: ValidationResultItem) -> None:
        """Add a finding. Errors, exceptions and fatal errors (and warnings if fail on
        warnings is enabled) render the file invalid.

        :raises IrrecoverableValidationError: if the finding is fatal or an exception,
            so the validation can not continue
        """
        self.results.append(vr)
        sev = vr.severity
        if sev in (ESeverity.fatal, ESeverity.exception, ESeverity.error):
            self._is_valid = False
        if self._fail_on_warnings and sev == ESeverity.warning:
            self._is_valid = False
        if self.logger is not None:
            if sev in (ESeverity.fatal, ESeverity.exception):
                self.logger.error("Fatal Error %s: %s", vr.section, vr.message)
            elif sev == ESeverity.error:
                self.logger.error("Error %s: %s", vr.section, vr.message)
            elif sev == ESeverity.warning:
                self.logger.warning("Warning %s: %s", vr.section, vr.message)
            elif sev == ESeverity.notice:
                self.logger.info("Notice %s: %s", vr.section, vr.message)
        if sev in (ESeverity.fatal, ESeverity.exception):
            raise IrrecoverableValidationError(vr.message)

    def get_results(self) -> List[ValidationResultItem]:
        return self.results

    # custom XML -------------------------------------------------------------
    def clear_custom_xml(self) -> None:
        self.custom_xml = ""

    def add_custom_xml(self, xml: str) -> None:
        self.custom_xml += xml

    def get_custom_xml(self) -> str:
        return self.custom_xml

    # metadata ---------------------------------------------------------------
    def set_format(self, fmt: str) -> None:
        self._format = fmt

    def get_format(self) -> str:
        return self._format

    def set_generation(self, generation: Optional[str]) -> "ValidationContext":
        self._generation = generation
        return self

    def get_generation(self) -> Optional[str]:
        return self._generation

    def set_profile(self, profile: str) -> "ValidationContext":
        self._profile = profile.strip()
        return self

    def get_profile(self) -> Optional[str]:
        return self._profile

    def set_signature(self, signature: Optional[str]) -> "ValidationContext":
        self._signature = signature
        return self

    def get_signature(self) -> Optional[str]:
        return self._signature

    def set_filename(self, filename: Optional[str]) -> None:
        self._filename = filename

    def get_filename(self) -> str:
        return self._filename or ""

    def set_fail_on_warnings(self, fail: bool) -> None:
        self._fail_on_warnings = fail

    # validity ---------------------------------------------------------------
    def is_valid(self) -> bool:
        return self._is_valid

    def set_invalid(self) -> None:
        self._is_valid = False

    def clear(self) -> None:
        """Remove all results and custom XML and mark the context as valid again."""
        self.results.clear()
        self._is_valid = True
        self.clear_custom_xml()

    def reset(self) -> None:
        """Clear the results and forget everything about the previous file."""
        self.clear()
        self._format = "CII"
        self._generation = None
        self._profile = None
        self._signature = None
        self._has_pdf = False
        self._filename = None

    # output -----------------------------------------------------------------
    def get_xml_result(self) -> str:
        res = [self.custom_xml]
        if self.results:
            res.append("<messages>")
            for item in self.results:
                res.append(item.get_xml_once())
                res.append("\n")
            res.append("</messages>")
        res.append('<summary status="%s"/>' % ("valid" if self._is_valid else "invalid"))
        return "".join(res)

    def get_csv_result(self) -> str:
        """The error type codes (sections) of all findings, comma separated."""
        return ",".join(str(item.section) for item in self.results)

    def get_csv_id_result(self) -> str:
        """The rule IDs of all findings, comma separated."""
        return ",".join(item.id for item in self.results if item.id)
