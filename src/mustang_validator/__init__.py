"""Python port of the e-invoice validator of the Mustang project
(https://github.com/ZUGFeRD/mustangproject, module ``validator``).

Validates ZUGFeRD 1/2, Factur-X, XRechnung (CII and UBL), EN 16931 UBL and Order-X
documents, standalone as XML or embedded in a PDF/A-3, and produces the same XML
validation report as the Java validator.

Example::

    from mustang_validator import ZUGFeRDValidator

    validator = ZUGFeRDValidator()
    report = validator.validate("invoice.pdf")
    print(report)
    print(validator.was_completely_valid())
"""

__version__ = "0.1.0"

#: the Mustang commit this port (code and validation artefacts) corresponds to
UPSTREAM_COMMIT = "125f8b7f10d000bef845363378cbaa79d3df15b2"

import logging as _logging  # noqa: E402

# findings are logged like in Java; a library stays silent unless logging is configured
_logging.getLogger(__name__).addHandler(_logging.NullHandler())

from .context import ValidationContext  # noqa: E402
from .model import EPart, ESeverity, IrrecoverableValidationError, ValidationResultItem  # noqa: E402
from .pdf_validator import PDFValidator  # noqa: E402
from .xml_validator import XMLValidator  # noqa: E402
from .zugferd_validator import ZUGFeRDValidator  # noqa: E402

__all__ = [
    "EPart",
    "ESeverity",
    "IrrecoverableValidationError",
    "PDFValidator",
    "UPSTREAM_COMMIT",
    "ValidationContext",
    "ValidationResultItem",
    "XMLValidator",
    "ZUGFeRDValidator",
    "__version__",
]
