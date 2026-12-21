"""Port of the abstract base class ``org.mustangproject.validator.Validator``."""

from __future__ import annotations

import logging
import threading
from typing import Dict

from lxml import etree

from .context import ValidationContext
from .model import EPart, ESeverity, ValidationResultItem
from .resources import schema_path

LOGGER = logging.getLogger(__name__)

_SCHEMA_CACHE: Dict[str, etree.XMLSchema] = {}
_SCHEMA_LOCK = threading.Lock()


def get_schema(schema: str) -> etree.XMLSchema:
    """Compile an XML schema below ``schema/`` on first use and cache it
    (Java: ``XMLTools.getValidator``)."""
    path = schema_path(schema)
    key = str(path)
    with _SCHEMA_LOCK:
        compiled = _SCHEMA_CACHE.get(key)
        if compiled is None:
            parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
            compiled = etree.XMLSchema(etree.parse(str(path), parser))
            _SCHEMA_CACHE[key] = compiled
    return compiled


class Validator:
    """An entity that reports validation results into a :class:`ValidationContext`,
    e.g. a PDF/A validator or an XML validator."""

    def __init__(self, ctx: ValidationContext):
        self.context = ctx
        #: load the file content as soon as the filename is set
        self.autoload = True

    def set_filename(self, filename: str) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def validate(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def get_xml_result(self) -> str:
        return self.context.get_xml_result()

    def get_validation_context(self) -> ValidationContext:
        return self.context

    def set_autoload(self, autoload: bool) -> None:
        self.autoload = autoload

    def validate_schema(self, xml_raw_data: bytes, schema: str, section: int, part: EPart) -> None:
        """Validate XML against an XML schema below ``schema/``.

        Like the Java validator, only the first problem is reported (as error with the
        given section), because the Java schema validator stops at the first error.
        """
        if not schema_path(schema).is_file():
            # Java falls back to an empty schema, which rejects every root element
            self.context.add_result_item(
                ValidationResultItem(ESeverity.error, "schema validation fails:schema %s not found" % schema)
                .set_section(section)
                .set_part(part)
            )
            return
        try:
            compiled = get_schema(schema)
        except (OSError, etree.XMLSchemaParseError, etree.XMLSyntaxError) as e:
            # Java logs IOExceptions while reading the schema and carries on
            LOGGER.error("could not load schema %s: %s", schema, e)
            return
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=True)
        try:
            doc = etree.fromstring(xml_raw_data, parser)
        except etree.XMLSyntaxError as e:
            line, column = e.position if e.position else (0, 0)
            self.context.add_result_item(
                ValidationResultItem(
                    ESeverity.error,
                    "schema validation fails:lineNumber: %s; columnNumber: %s; %s" % (line, column, e.msg),
                )
                .set_section(section)
                .set_part(part)
            )
            return
        if not compiled.validate(doc):
            first = compiled.error_log[0] if len(compiled.error_log) else None
            if first is None:
                message = "schema validation fails"
            else:
                message = "schema validation fails:lineNumber: %s; columnNumber: %s; %s" % (
                    first.line,
                    first.column,
                    first.message,
                )
            self.context.add_result_item(
                ValidationResultItem(ESeverity.error, message).set_section(section).set_part(part)
            )
