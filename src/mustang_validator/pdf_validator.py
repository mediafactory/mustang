"""Port of ``org.mustangproject.validator.PDFValidator``: validates the PDF/A part of a
Factur-X/ZUGFeRD invoice.

Differences to the Java version, caused by the lack of a Python veraPDF:

* The PDF/A validation is delegated to the veraPDF command line tool if it is
  available (``verapdf`` on the PATH, or the path in ``MUSTANG_VERAPDF``). Its machine
  readable report is embedded into the validation report like in Java.
* Without veraPDF the PDF/A conformance is *not* checked; a notice (section 7) says so,
  and the PDF/A flavour (which veraPDF would auto-detect from the XMP metadata) is
  read from the ``pdfaid`` XMP properties so that "Not a PDF/A-3" is still reported.
* Embedded files and XMP metadata are read with pikepdf instead of PDFBox.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import traceback
import xml.parsers.expat
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from lxml import etree

from .context import ValidationContext
from .model import EPart, ESeverity, IrrecoverableValidationError, ValidationResultItem
from .validator import Validator
from .xmltools import remove_bom

LOGGER = logging.getLogger(__name__)

PDF_A_3_FLAVOURS = ("3A", "3B", "3U")

#: file names of the invoice XML in a PDF (ZUGFeRD 1 and 2, Factur-X, XRechnung, Order-X, Deliver-X)
VALID_XML_FILENAMES = (
    "ZUGFeRD-invoice.xml",
    "zugferd-invoice.xml",
    "factur-x.xml",
    "xrechnung.xml",
    "order-x.xml",
    "cida.xml",
)

VALID_CONFORMANCE_LEVELS = (
    "BASIC WL", "BASIC", "MINIMUM", "EN 16931", "COMFORT", "CIUS", "EXTENDED", "EXTENDED-CTC-FR", "XRECHNUNG",
)
VALID_DOCUMENT_TYPES = ("INVOICE", "ORDER", "ORDER_RESPONSE", "ORDER_CHANGE")
VALID_DOCUMENT_FILENAMES = ("factur-x.xml", "ZUGFeRD-invoice.xml", "zugferd-invoice.xml", "xrechnung.xml", "order-x.xml")
# 1.2, 2.0-2.3 and 3.0 are for XRechnung, 2p0 can be ZF 2.0, 2.1, 2.1.1
VALID_VERSIONS = ("1.0", "1p0", "2p0", "3p0", "1.2", "2.0", "2.1", "2.2", "2.3", "3.0")

#: byte signatures of authoring tools, checked in this order
SIGNATURES: Tuple[Tuple[bytes, str], ...] = (
    (b"Symtrax", "Symtrax"),
    (b"via mustangproject", "Mustang"),
    (b"by Alexis de Lattre", "Factur/X Python"),
    (b"intarsys ", "Intarsys"),
    (b"Konik", "Konik"),
    (b"pdfMachine from Broadgun Software", "pdfMachine"),
    (b"%%Invocation:", "Ghostscript"),
    (b"CIB pdf brewer", "CIB pdf brewer"),
    (b"lexoffice", "Lexware office"),
    (b"s2industries.ZUGFeRD.PDF", "ZUGFeRD.PDF-csharp"),
    (b"FactoorSharp", "FactoorSharp"),
    (b"sevdesk", "sevdesk"),
)


# ---------------------------------------------------------------------------
# PDF content extraction (port of the relevant part of ZUGFeRDImporter)
# ---------------------------------------------------------------------------


@dataclass
class PdfContent:
    xmp: Optional[str] = None
    invoice_xml: Optional[bytes] = None
    additional_data: Dict[str, bytes] = field(default_factory=dict)
    has_xml_file_attachment: bool = False
    attachment_names: List[str] = field(default_factory=list)


def _pdf_string(obj) -> Optional[str]:
    if obj is None:
        return None
    try:
        return str(obj)
    except Exception:  # noqa: BLE001
        return None


def extract_pdf_content(content: bytes) -> PdfContent:
    """Read XMP metadata and embedded files of a PDF. Problems are logged and ignored,
    like ``ZUGFeRDImporter`` does."""
    result = PdfContent()
    try:
        import pikepdf
    except ImportError:  # pragma: no cover - depends on installation
        LOGGER.error("pikepdf is not installed; it is required to read PDF files (pip install pikepdf)")
        return result
    try:
        with pikepdf.open(io.BytesIO(content)) as pdf:
            root = pdf.Root
            metadata = root.get("/Metadata")
            if metadata is not None:
                try:
                    result.xmp = metadata.read_bytes().decode("utf-8", errors="replace")
                except Exception as e:  # noqa: BLE001
                    LOGGER.error("could not read XMP metadata: %s", e)
            names = root.get("/Names")
            embedded = names.get("/EmbeddedFiles") if names is not None else None
            if embedded is None:
                return result
            seen = set()
            for filespec in _walk_name_tree(embedded, seen, 0):
                _extract_file(filespec, result)
    except Exception as e:  # noqa: BLE001 - like the Java importer: log and ignore
        LOGGER.error("Failed to parse PDF: %s", e)
    return result


def _walk_name_tree(node, seen, depth):
    if depth > 32:
        return
    try:
        key = node.objgen
    except Exception:  # noqa: BLE001
        key = None
    if key is not None and key != (0, 0):
        if key in seen:
            return
        seen.add(key)
    names = node.get("/Names")
    if names is not None:
        for i in range(1, len(names), 2):
            yield names[i]
    kids = node.get("/Kids")
    if kids is not None:
        for kid in kids:
            yield from _walk_name_tree(kid, seen, depth + 1)


def _extract_file(filespec, result: PdfContent) -> None:
    try:
        # PDFBox getFilename(): the unicode file name first, then the F entry
        filename = _pdf_string(filespec.get("/UF")) or _pdf_string(filespec.get("/F"))
        if filename is None:
            return
        result.attachment_names.append(filename)
        if filename.upper().endswith(".XML"):
            result.has_xml_file_attachment = True
        ef = filespec.get("/EF")
        stream = None
        if ef is not None:
            stream = ef.get("/F")
            if stream is None:
                stream = ef.get("/UF")
        if stream is None:
            return
        data = stream.read_bytes()
        if filename in VALID_XML_FILENAMES:
            result.invoice_xml = data
        if filename.startswith("additional_data"):
            result.additional_data[filename] = data
    except Exception as e:  # noqa: BLE001
        LOGGER.error("could not read embedded file: %s", e)


# ---------------------------------------------------------------------------
# XMP: parsed without namespace awareness, like XMLTools.getDocumentBuilder(false)
# ---------------------------------------------------------------------------


class _Node:
    __slots__ = ("name", "attrs", "children", "parent")

    def __init__(self, name, attrs, parent):
        self.name = name
        self.attrs = attrs
        self.children = []
        self.parent = parent

    @property
    def local_name(self) -> str:
        return self.name.split(":", 1)[-1]

    def text_content(self) -> str:
        return "".join(c if isinstance(c, str) else c.text_content() for c in self.children)

    def iter(self):
        yield self
        for c in self.children:
            if isinstance(c, _Node):
                yield from c.iter()


class XmpParseError(Exception):
    pass


def parse_xml_without_namespaces(text: str) -> _Node:
    """Parse XML without namespace processing (undeclared prefixes are fine);
    DOCTYPE declarations are rejected."""
    parser = xml.parsers.expat.ParserCreate()
    document = _Node("#document", {}, None)
    current = [document]

    def start(name, attrs):
        node = _Node(name, attrs, current[-1])
        current[-1].children.append(node)
        current.append(node)

    def end(name):
        current.pop()

    def chars(data):
        current[-1].children.append(data)

    def doctype(*args):
        raise XmpParseError("DOCTYPE is disallowed")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.StartDoctypeDeclHandler = doctype
    try:
        parser.Parse(text, True)
    except xml.parsers.expat.ExpatError as e:
        raise XmpParseError(str(e)) from e
    return document


def xmp_values(document: _Node, name: str) -> List[str]:
    """Values of ``//*[local-name()=name] | //*[local-name()="Description"]/@name``,
    in document order."""
    values = []
    for node in document.iter():
        if node is document:
            continue
        if node.local_name == name:
            values.append(node.text_content())
        if node.local_name == "Description":
            for attr_name, attr_value in node.attrs.items():
                if attr_name.split(":", 1)[-1] == name:
                    values.append(attr_value)
    return values


def pdfa_flavour_from_xmp(xmp: Optional[str]) -> Optional[str]:
    """The PDF/A flavour declared in the XMP metadata, e.g. ``3B``, or ``None``."""
    if not xmp:
        return None
    if xmp.find("<") > 0:
        xmp = xmp[xmp.find("<"):]
    try:
        document = parse_xml_without_namespaces(xmp)
    except XmpParseError:
        return None
    parts = [v.strip() for v in xmp_values(document, "part")]
    conformances = [v.strip().upper() for v in xmp_values(document, "conformance")]
    if not parts:
        return None
    return parts[0] + (conformances[0] if conformances else "")


# ---------------------------------------------------------------------------
# veraPDF
# ---------------------------------------------------------------------------


@dataclass
class PdfAResult:
    compliant: bool
    flavour: Optional[str]
    report_xml: str


class VeraPdfError(Exception):
    pass


def find_verapdf() -> Optional[str]:
    configured = os.environ.get("MUSTANG_VERAPDF")
    if configured:
        return configured
    return shutil.which("verapdf")


_PROFILE_RE = re.compile(r"PDF/A-(\d)([A-Za-z]?)")


def run_verapdf(executable: str, content: bytes, filename: str, timeout: int = 600) -> PdfAResult:
    """Validate a PDF with the veraPDF command line tool (auto-detected flavour) and read its
    machine readable report."""
    basename = os.path.basename(filename) or "document.pdf"
    with tempfile.TemporaryDirectory(prefix="mustang-verapdf-") as tmp:
        path = os.path.join(tmp, basename)
        with open(path, "wb") as f:
            f.write(content)
        try:
            proc = subprocess.run(
                [executable, "--format", "mrr", path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise VeraPdfError("veraPDF could not be run: %s" % e) from e
    output = proc.stdout
    start = output.find(b"<")
    if start < 0:
        raise VeraPdfError("veraPDF produced no report: " + proc.stderr.decode("utf-8", "replace").strip())
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    try:
        report = etree.fromstring(output[start:], parser)
    except etree.XMLSyntaxError as e:
        raise VeraPdfError("veraPDF report could not be read: %s" % e) from e
    # the report names the temporary file; show the original name instead
    for name in report.iter("name"):
        if name.getparent() is not None and name.getparent().tag == "item":
            name.text = basename
    validation = report.find(".//validationReport")
    if validation is None:
        messages = [m.text or "" for m in report.iter("exceptionMessage")]
        raise VeraPdfError("veraPDF could not validate the file" + (": " + "; ".join(messages) if messages else ""))
    match = _PROFILE_RE.search(validation.get("profileName", ""))
    flavour = (match.group(1) + match.group(2).upper()) if match else None
    report_xml = etree.tostring(report, encoding="unicode")
    return PdfAResult(compliant=validation.get("isCompliant") == "true", flavour=flavour, report_xml=report_xml)


# ---------------------------------------------------------------------------
# the validator
# ---------------------------------------------------------------------------


class PDFValidator(Validator):
    def __init__(self, ctx: ValidationContext, verapdf: Optional[str] = "auto"):
        """
        :param verapdf: path of the veraPDF executable, ``"auto"`` to look it up
            (``MUSTANG_VERAPDF`` or ``verapdf`` on the PATH) or ``None`` to skip the
            PDF/A validation
        """
        super().__init__(ctx)
        self.pdf_filename = ""
        self.file_contents: bytes = b""
        self.pdf_report = ""
        self.signature: Optional[str] = None
        self.zf_xml: Optional[str] = None
        self.verapdf = find_verapdf() if verapdf == "auto" else verapdf
        self.pdf_content: Optional[PdfContent] = None

    def set_filename(self, filename: str) -> None:
        self.pdf_filename = filename
        if self.autoload:
            try:
                with open(filename, "rb") as f:
                    self.file_contents = f.read()
            except OSError:
                raise IrrecoverableValidationError("Could not read file")

    def set_file_contents(self, contents: bytes) -> None:
        self.file_contents = contents

    def set_filename_and_contents(self, filename: str, contents: bytes) -> None:
        self.pdf_filename = filename
        self.file_contents = contents

    def get_raw_xml(self) -> Optional[str]:
        """The XML of the embedded invoice."""
        return self.zf_xml

    def get_signature(self) -> Optional[str]:
        """The authoring tool used to create the file, if recognizable."""
        return self.signature

    def validate(self) -> None:
        ctx = self.context
        self.zf_xml = None
        self.pdf_report = ""
        if not self.file_contents.startswith(b"%PDF"):
            ctx.add_result_item(
                ValidationResultItem(ESeverity.fatal, "Not a PDF file " + self.pdf_filename)
                .set_section(20)
                .set_part(EPart.pdf)
            )
        start = time.time()

        # step 1: validate PDF/A
        pdfa: Optional[PdfAResult] = None
        if self.verapdf:
            try:
                pdfa = run_verapdf(self.verapdf, self.file_contents, self.pdf_filename)
                self.pdf_report = pdfa.report_xml
            except Exception as e:  # noqa: BLE001 - reported like in Java
                ctx.add_result_item(
                    ValidationResultItem(ESeverity.exception, str(e))
                    .set_section(7)
                    .set_part(EPart.pdf)
                    .set_stacktrace(traceback.format_exc())
                )
        else:
            ctx.add_result_item(
                ValidationResultItem(
                    ESeverity.notice,
                    "PDF/A conformance not checked: veraPDF is not available "
                    "(install it or set MUSTANG_VERAPDF to its executable)",
                )
                .set_section(7)
                .set_part(EPart.pdf)
            )

        # step 2: validate XMP
        content = extract_pdf_content(self.file_contents)
        self.pdf_content = content
        xmp = content.xmp
        if xmp is not None and xmp.find("<") > 0:
            xmp = xmp[xmp.find("<"):]

        if not xmp:
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "Invalid XMP Metadata not found").set_section(17).set_part(EPart.pdf)
            )
        else:
            self._validate_xmp(xmp, content)

        if content.invoice_xml is not None:
            self.zf_xml = remove_bom(content.invoice_xml).decode("utf-8", errors="replace")

        # step 3: find signatures
        self.signature = None
        for marker, name in SIGNATURES:
            if marker in self.file_contents:
                self.signature = name
                break
        ctx.set_signature(self.signature)

        # step 4: validate additional data
        for name, data in content.additional_data.items():
            LOGGER.info("validating additionalData %s", name)
            self.validate_schema(data, "ad/basic/additional_data_base_schema.xsd", 2, EPart.pdf)

        end = time.time()
        if pdfa is not None:
            if not pdfa.compliant:
                ctx.set_invalid()
            flavour = pdfa.flavour
        else:
            flavour = pdfa_flavour_from_xmp(content.xmp)
        if flavour not in PDF_A_3_FLAVOURS:
            ctx.add_result_item(ValidationResultItem(ESeverity.error, "Not a PDF/A-3").set_section(23).set_part(EPart.pdf))

        signature = ctx.get_signature() if ctx.get_signature() is not None else "unknown"
        ctx.add_custom_xml(
            self.pdf_report
            + '<info><signature>%s</signature><duration unit="ms">%d</duration></info>'
            % (signature, int((end - start) * 1000))
        )

    def _validate_xmp(self, xmp: str, content: PdfContent) -> None:
        """Check the Factur-X/ZUGFeRD extension schema properties of the XMP metadata."""
        ctx = self.context
        try:
            document = parse_xml_without_namespaces(xmp)
        except XmpParseError:
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: Could not parse XMP metadata (XML invalid)")
                .set_section(28)
                .set_part(EPart.pdf)
            )
            return

        values = xmp_values(document, "ConformanceLevel")
        if not values:
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: ConformanceLevel not found")
                .set_section(11)
                .set_part(EPart.pdf)
            )
        if not any(v in VALID_CONFORMANCE_LEVELS for v in values):
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: ConformanceLevel contains invalid value")
                .set_section(12)
                .set_part(EPart.pdf)
            )

        values = xmp_values(document, "DocumentType")
        if not values:
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: DocumentType not found")
                .set_section(13)
                .set_part(EPart.pdf)
            )
        if not any(v in VALID_DOCUMENT_TYPES for v in values):
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: DocumentType invalid")
                .set_section(14)
                .set_part(EPart.pdf)
            )

        values = xmp_values(document, "DocumentFileName")
        if not values:
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: DocumentFileName not found")
                .set_section(21)
                .set_part(EPart.pdf)
            )
        if not any(v in VALID_DOCUMENT_FILENAMES for v in values):
            if content.has_xml_file_attachment:
                ctx.add_result_item(
                    ValidationResultItem(ESeverity.notice, "Potentially incorrectly named XML file attachments detected")
                    .set_section(17)
                    .set_part(EPart.pdf)
                )
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: DocumentFileName contains invalid value")
                .set_section(19)
                .set_part(EPart.pdf)
            )

        values = xmp_values(document, "Version")
        if not values:
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: Version not found")
                .set_section(15)
                .set_part(EPart.pdf)
            )
        if not any(v in VALID_VERSIONS for v in values):
            ctx.add_result_item(
                ValidationResultItem(ESeverity.error, "XMP Metadata: Version contains invalid value")
                .set_section(16)
                .set_part(EPart.pdf)
            )
