"""An SVG logo, rewritten from an allow-list (docs/belfry-agents.md §10, ONB-101).

An SVG is a document: it can carry scripts, event handlers, links out and other documents. The
belfry's logo shows on its homepage, in the chat and in e-mails, so an uploaded SVG is never kept
as it came. ``clean`` parses it (no DOCTYPE, no entities), keeps only the elements and attributes
of the allow-list below and writes a new document from them. Anything that can run, fetch or
embed (``script``, ``foreignObject``, ``image``, ``use`` of another file, ``style`` elements,
``on*`` attributes, ``href`` to anything but ``#id``, ``url()`` to anything but ``#id``) makes it
refuse: when unsure, no.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET  # noqa: S405 — DOCTYPE and entities are refused before parsing

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
MAX_BYTES = 2 * 1024 * 1024
MAX_ELEMENTS = 5000

ELEMENTS = {
    "svg", "g", "defs", "title", "desc", "symbol", "use",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan",
    "linearGradient", "radialGradient", "stop", "clipPath", "mask", "pattern",
}  # fmt: skip
ATTRIBUTES = {
    "id", "class", "viewBox", "width", "height", "x", "y", "x1", "y1", "x2", "y2",
    "cx", "cy", "r", "rx", "ry", "d", "points", "transform", "preserveAspectRatio",
    "fill", "fill-opacity", "fill-rule", "clip-rule", "stroke", "stroke-width",
    "stroke-opacity", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
    "stroke-dasharray", "stroke-dashoffset", "opacity", "color", "display", "visibility",
    "clip-path", "mask", "offset", "stop-color", "stop-opacity", "gradientUnits",
    "gradientTransform", "spreadMethod", "fx", "fy", "fr", "patternUnits",
    "patternContentUnits", "patternTransform", "clipPathUnits", "maskUnits",
    "maskContentUnits", "font-family", "font-size", "font-weight", "font-style",
    "text-anchor", "dominant-baseline", "letter-spacing", "dx", "dy", "rotate",
    "vector-effect", "shape-rendering", "href", "version",
}  # fmt: skip
URL = re.compile(r"url\s*\(", re.I)
URL_OK = re.compile(r"^url\(\s*#[A-Za-z0-9_.:-]+\s*\)$")
FRAGMENT = re.compile(r"^#[A-Za-z0-9_.:-]+$")
BAD_VALUE = re.compile(r"(javascript|vbscript|data)\s*:|expression\s*\(|[<>]", re.I)


class Refused(ValueError):
    """The SVG can't be checked: use a PNG instead."""


def looks_like_svg(body: bytes) -> bool:
    head = body[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return head.startswith(b"<svg") or (
        head.startswith(b"<?xml") and b"<svg" in body[:4096].lower()
    )


def _local(tag: str) -> tuple[str, str]:
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return "", tag


def clean(body: bytes) -> bytes:
    """BODY as a safe SVG document, or :class:`Refused`."""
    if len(body) > MAX_BYTES:
        raise Refused("too big")
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise Refused("not UTF-8") from exc
    low = text.lower()
    if "<!doctype" in low or "<!entity" in low or "<?xml-stylesheet" in low:
        raise Refused("DOCTYPE, entity or stylesheet")
    try:
        root = ET.fromstring(text)  # noqa: S314 — no DOCTYPE, so no entities to expand
    except ET.ParseError as exc:
        raise Refused("not well formed") from exc
    ns, name = _local(root.tag)
    if name != "svg" or ns not in ("", SVG_NS):
        raise Refused("not an svg")
    count = 0

    def copy(el: ET.Element) -> ET.Element:
        nonlocal count
        count += 1
        if count > MAX_ELEMENTS:
            raise Refused("too many elements")
        ens, ename = _local(el.tag)
        if ens not in ("", SVG_NS) or ename not in ELEMENTS:
            raise Refused(f"element {ename}")
        out = ET.Element(ename)
        for key, value in el.attrib.items():
            ans, aname = _local(key)
            if aname.lower().startswith("on"):
                raise Refused("event handler")
            if ans not in ("", XLINK_NS) or aname not in ATTRIBUTES:
                continue  # an attribute we don't draw with: left out
            value = value.strip()
            if aname == "href":
                if not FRAGMENT.match(value):
                    raise Refused("a link out")
            elif BAD_VALUE.search(value):
                raise Refused("a value that can run")
            elif URL.search(value) and not URL_OK.match(value):
                raise Refused("url() to elsewhere")
            out.set(aname, value)
        out.text = el.text if ename in ("text", "tspan", "title", "desc") else None
        for child in el:
            out.append(copy(child))
            out[-1].tail = None
        return out

    clean_root = copy(root)
    clean_root.set("xmlns", SVG_NS)
    return ET.tostring(clean_root, encoding="utf-8", xml_declaration=False)


__all__ = ["clean", "looks_like_svg", "Refused"]
