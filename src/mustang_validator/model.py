"""Basic types of the validator.

Port of the Java classes ``ESeverity``, ``EPart``, ``IrrecoverableValidationError``
and ``ValidationResultItem`` from ``org.mustangproject.validator``.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from .xmltools import escape_attribute_entities, escape_element_entities


class ESeverity(Enum):
    """How serious a finding is (Java: ``ESeverity``)."""

    notice = "notice"
    warning = "warning"
    error = "error"
    fatal = "fatal"
    exception = "exception"


class EPart(Enum):
    """The part of the file a finding refers to (Java: ``EPart``).

    fx = Factur-X/ZUGFeRD, ox = Order-X, xr = XRechnung, pdf = the PDF part.
    """

    fx = "fx"
    ox = "ox"
    xr = "xr"
    pdf = "pdf"
    none = "none"


class IrrecoverableValidationError(Exception):
    """A validation error so severe that the validation has to be aborted,
    e.g. when no XML is found at all (Java: ``IrrecoverableValidationError``)."""


class ValidationResultItem:
    """One finding of a validation, usually a warning or an error
    (Java: ``ValidationResultItem``).

    The setters return the item itself, like the fluent interface of the Java class.
    """

    def __init__(self, severity: ESeverity, message: str):
        self.severity: ESeverity = severity
        self.message: str = message if message is not None else "null"
        self.location: Optional[str] = None
        self.section: int = -1
        self.id: str = ""
        self.criterion: Optional[str] = None
        self.stacktrace: Optional[str] = None
        self.part: Optional[EPart] = None
        self._has_been_output = False

    # fluent setters -------------------------------------------------------
    def set_message(self, msg: str) -> "ValidationResultItem":
        self.message = msg
        return self

    def set_section(self, section: int) -> "ValidationResultItem":
        self.section = section
        return self

    def set_location(self, location: Optional[str]) -> "ValidationResultItem":
        self.location = location
        return self

    def set_part(self, part: EPart) -> "ValidationResultItem":
        self.part = part
        return self

    def set_severity(self, severity: ESeverity) -> "ValidationResultItem":
        self.severity = severity
        return self

    def set_stacktrace(self, stacktrace: Optional[str]) -> "ValidationResultItem":
        self.stacktrace = stacktrace
        return self

    def set_criterion(self, criterion: Optional[str]) -> "ValidationResultItem":
        self.criterion = criterion
        return self

    def set_id(self, rule_id: str) -> "ValidationResultItem":
        self.id = rule_id
        return self

    # output ---------------------------------------------------------------
    def get_xml(self) -> str:
        """The finding as element of the validation report. The element name is the
        severity (error, exception, warning or notice); fatal findings are written as error."""
        tagname = "error"
        if self.severity == ESeverity.exception:
            tagname = "exception"
        elif self.severity == ESeverity.warning:
            tagname = "warning"
        elif self.severity == ESeverity.notice:
            tagname = "notice"
        attributes = ""
        contents = ""
        if self.section != -1:
            attributes += ' type="%d"' % self.section
        if self.location is not None:
            attributes += ' location="%s"' % escape_attribute_entities(self.location)
        if self.criterion is not None:
            attributes += ' criterion="%s"' % escape_attribute_entities(self.criterion)
        if self.stacktrace is not None:
            contents += "<stacktrace>" + escape_attribute_entities(self.stacktrace) + "</stacktrace>"
        self._has_been_output = True
        return "<%s%s>%s</%s>" % (tagname, attributes, escape_element_entities(self.message + contents), tagname)

    def get_xml_once(self) -> str:
        """Like :meth:`get_xml`, but an empty string if the item has already been output."""
        if self._has_been_output:
            return ""
        return self.get_xml()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "ValidationResultItem(%s, section=%s, id=%r, %r)" % (
            self.severity.name,
            self.section,
            self.id,
            self.message,
        )
