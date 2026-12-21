"""XML helper functions.

Port of the parts of ``org.mustangproject.XMLTools`` the validator uses, plus a
secure XML parser equivalent to ``XMLTools.getDocumentBuilder``.
"""

from __future__ import annotations

from typing import Union

from lxml import etree

UTF8_BOM = b"\xef\xbb\xbf"


def remove_bom(data: bytes) -> bytes:
    """Remove a leading UTF-8 byte order mark (Java: ``XMLTools.removeBOM``)."""
    if data[:3] == UTF8_BOM:
        return data[3:]
    return data


def encode_xml(s) -> str:
    """Escape a string for use in XML text or attributes (Java: ``XMLTools.encodeXML``).

    Characters outside ASCII are written as numeric character references like the Java
    implementation does.
    """
    if s is None:
        return ""
    out = []
    for ch in str(s):
        c = ord(ch)
        if c < 0x80:
            if ch == "<":
                out.append("&lt;")
            elif ch == ">":
                out.append("&gt;")
            elif ch == "&":
                out.append("&amp;")
            elif ch == '"':
                out.append("&quot;")
            elif ch == "'":
                out.append("&apos;")
            elif c < 0x20 and ch not in "\t\n\r":
                # not allowed in XML 1.0, dropped
                continue
            else:
                out.append(ch)
        else:
            out.append("&#%d;" % c)
    return "".join(out)


def _escape(s: str, attribute: bool) -> str:
    out = []
    for ch in s:
        if ch == "<":
            out.append("&lt;")
        elif ch == ">":
            out.append("&gt;")
        elif ch == "&":
            out.append("&amp;")
        elif attribute and ch == '"':
            out.append("&quot;")
        elif attribute and ch in "\t\n\r":
            out.append("&#%d;" % ord(ch))
        elif ord(ch) < 0x20 and ch not in "\t\n\r":
            out.append("&#%d;" % ord(ch))
        else:
            out.append(ch)
    return "".join(out)


def escape_element_entities(s: str) -> str:
    """Escape text content (Java: ``XMLTools.escapeElementEntities``, i.e. dom4j's XMLWriter)."""
    return _escape(s, attribute=False)


def escape_attribute_entities(s: str) -> str:
    """Escape an attribute value (Java: ``XMLTools.escapeAttributeEntities``)."""
    return _escape(s, attribute=True)


class DoctypeNotAllowedError(ValueError):
    """Raised when a document contains a DOCTYPE declaration, which the Java parser
    rejects (``disallow-doctype-decl``) to prevent XXE attacks."""

    def __init__(self, message: str = "DOCTYPE is disallowed when the feature "
                 '"http://apache.org/xml/features/disallow-doctype-decl" set to true.'):
        super().__init__(message)


def _secure_parser(force_utf8: bool) -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=True,
        remove_blank_text=False,
        encoding="utf-8" if force_utf8 else None,
    )


def parse_xml(data: Union[str, bytes]) -> etree._ElementTree:
    """Parse XML safely, like ``XMLTools.getDocumentBuilder(true)``.

    A ``str`` is parsed like Java parses a String via a ``StringReader``: an encoding
    given in the XML declaration is ignored. ``bytes`` are parsed honouring the
    declaration. DOCTYPE declarations are rejected.
    """
    if isinstance(data, str):
        tree = etree.ElementTree(etree.fromstring(data.encode("utf-8"), _secure_parser(force_utf8=True)))
    else:
        tree = etree.ElementTree(etree.fromstring(data, _secure_parser(force_utf8=False)))
    if tree.docinfo.doctype:
        raise DoctypeNotAllowedError()
    return tree


def local_name(element) -> str:
    """Local name (without namespace) of an lxml element."""
    tag = element.tag
    if not isinstance(tag, str):
        return ""
    if tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def text_content(node) -> str:
    """DOM ``getTextContent()``: the concatenated text of the node and its descendants."""
    if node is None:
        return ""
    if isinstance(node, str):
        return str(node)
    return "".join(node.itertext())
