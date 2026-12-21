"""Running Schematron rules that have been compiled to XSLT 2.0/3.0.

The Java validator uses ph-schematron (``SchematronResourceXSLT``), which runs the
stylesheets with Saxon-HE. Here the same stylesheets are run with SaxonC-HE via the
``saxonche`` package, so the rules are evaluated by the same XSLT engine family.
Compiled stylesheets are cached for the lifetime of the process, because compiling
the large Factur-X stylesheets takes several seconds.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Dict

from lxml import etree

from .resources import resource_path


class SchematronError(Exception):
    """The stylesheet could not be compiled or applied."""


class InvalidSchematronError(ValueError):
    """The stylesheet is not a usable (compiled) Schematron."""


_lock = threading.RLock()
_processor = None
_executables: Dict[str, object] = {}


def _get_processor():
    global _processor
    if _processor is None:
        try:
            from saxonche import PySaxonProcessor
        except ImportError as e:  # pragma: no cover - depends on installation
            raise SchematronError(
                "saxonche is not installed; it is required for the Schematron validation "
                "(pip install saxonche)"
            ) from e
        _processor = PySaxonProcessor(license=False)
    return _processor


def _compile(classpath_name: str):
    executable = _executables.get(classpath_name)
    if executable is not None:
        return executable
    path = resource_path(classpath_name)
    if not path.is_file() and Path(classpath_name).is_file():
        path = Path(classpath_name)  # a stylesheet outside the resources, e.g. in tests
    if not path.is_file():
        raise InvalidSchematronError("%s is invalid Schematron!" % classpath_name)
    proc = _get_processor()
    xslt = proc.new_xslt30_processor()
    try:
        executable = xslt.compile_stylesheet(stylesheet_file=str(path))
    except Exception as e:
        raise InvalidSchematronError("%s is invalid Schematron! %s" % (classpath_name, e)) from e
    if executable is None:  # older saxonche versions report errors this way
        message = getattr(xslt, "error_message", "") or ""
        raise InvalidSchematronError("%s is invalid Schematron! %s" % (classpath_name, message))
    _executables[classpath_name] = executable
    return executable


def apply_schematron(xml: str, classpath_name: str) -> etree._Element:
    """Apply a compiled Schematron (XSLT) to an XML string and return the SVRL report.

    :param xml: the XML to check, as string (an encoding in its declaration is ignored,
        like for the ``StringReader`` the Java code uses)
    :param classpath_name: the Java classpath name of the stylesheet, e.g.
        ``/xslt/ZF_260/FACTUR-X_EN16931.xslt``
    :raises InvalidSchematronError: if the stylesheet can not be compiled
    :raises SchematronError: if it can not be applied or produces no report
    """
    with _lock:
        executable = _compile(classpath_name)
        proc = _get_processor()
        try:
            node = proc.parse_xml(xml_text=xml)
            executable.set_global_context_item(xdm_item=node)
            result = executable.transform_to_string(xdm_node=node)
        except Exception as e:
            raise SchematronError(str(e)) from e
        finally:
            try:
                executable.clear_parameters()
            except Exception:  # pragma: no cover - not available in all versions
                pass
    if not result:
        raise SchematronError("%s did not produce a validation report" % classpath_name)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True, encoding="utf-8")
    try:
        return etree.fromstring(result.encode("utf-8"), parser)
    except etree.XMLSyntaxError as e:
        raise SchematronError("%s did not produce a readable validation report: %s" % (classpath_name, e)) from e
