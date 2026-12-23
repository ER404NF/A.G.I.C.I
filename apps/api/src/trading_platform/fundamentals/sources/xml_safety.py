"""Hardened XML parsing for filing content, which is untrusted (M8.91, M8.92; tests 101-103).

A document that declares a DTD or an entity is refused outright, before any tree is built. That one
rule covers external entity resolution (XXE), network DTD retrieval and entity expansion: without a
declaration there is nothing to resolve or expand. XBRL instances need neither.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any, NoReturn
from xml.parsers import expat

MAX_XML_BYTES = 100 * 1024 * 1024  # M8.93


class UnsafeXmlError(ValueError):
    """The document is too large, declares a DTD or entity, or is not well-formed XML."""


def _refuse(*_: Any) -> NoReturn:
    raise UnsafeXmlError("a DTD or entity declaration is not allowed in filing XML")


def check_xml(content: bytes, *, max_bytes: int = MAX_XML_BYTES) -> None:
    if len(content) > max_bytes:
        raise UnsafeXmlError(f"the XML document exceeds {max_bytes} bytes")
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse
    try:
        parser.Parse(content, True)
    except expat.ExpatError as exc:
        raise UnsafeXmlError("the document is not well-formed XML") from exc


def parse_xml(content: bytes, *, max_bytes: int = MAX_XML_BYTES) -> ET.Element:
    check_xml(content, max_bytes=max_bytes)
    return ET.fromstring(content)  # noqa: S314 - declarations were refused above
