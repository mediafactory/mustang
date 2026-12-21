"""Access to the validation artefacts (XML schemas and Schematron XSLTs).

The files below ``resources/`` are copied unchanged from
``validator/src/main/resources`` of the Mustang project by ``scripts/sync_upstream.py``.
Classpath names used by the Java code (e.g. ``/xslt/ZF_260/FACTUR-X_EN16931.xslt``)
map to ``resources/xslt/ZF_260/FACTUR-X_EN16931.xslt``.
"""

from __future__ import annotations

import os
from pathlib import Path

#: directory containing ``schema/`` and ``xslt/``; can be overridden with the
#: environment variable ``MUSTANG_VALIDATOR_RESOURCES``, e.g. to test new artefacts
RESOURCE_DIR = Path(os.environ.get("MUSTANG_VALIDATOR_RESOURCES", Path(__file__).parent / "resources")).resolve()


def resource_path(classpath_name: str) -> Path:
    """Map a Java classpath resource name such as ``/xslt/XR_30/XRechnung-CII-validation.xsl``
    to the file in the resource directory."""
    return RESOURCE_DIR / classpath_name.lstrip("/")


def schema_path(schema: str) -> Path:
    """Path of an XML schema below ``schema/``, e.g. ``ZF_260/EN16931/Factur-X_EN16931.xsd``."""
    return RESOURCE_DIR / "schema" / schema
