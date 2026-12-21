from pathlib import Path

import pytest
from lxml import etree

from mustang_validator import IrrecoverableValidationError, ValidationContext, XMLValidator

RESOURCES = Path(__file__).parent / "resources"


def resource(name: str) -> str:
    return str(RESOURCES / name)


def report_root(report: str):
    return etree.fromstring(report.encode("utf-8"))


def count(root, xpath: str) -> int:
    return int(root.xpath("count(%s)" % xpath))


def status(root, xpath: str = "/validation/summary/@status") -> str:
    return root.xpath("string(%s)" % xpath)


def validate_xml_file(name: str, disable_notices: bool = False, disable_arithmetic_check: bool = False):
    """Validate like the Java XMLValidatorTest: XMLValidator with its own context,
    result wrapped in <validation>."""
    ctx = ValidationContext(None)
    xv = XMLValidator(ctx)
    if disable_notices:
        xv.disable_notices()
    if disable_arithmetic_check:
        xv.disable_arithmetic_check()
    try:
        xv.set_filename(resource(name))
        xv.validate()
    except IrrecoverableValidationError:
        pass  # will be in the XML output anyway
    report = "<validation>" + xv.get_xml_result() + "</validation>"
    return ctx, report_root(report), report


@pytest.fixture
def xml_result():
    return validate_xml_file
