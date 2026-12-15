"""An SVG logo is rewritten from an allow-list, or refused (svgclean.py, ONB-101)."""

from __future__ import annotations

import pytest

from belfry_onboarding import svgclean

OK = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs><linearGradient id="g">'
    b'<stop offset="0" stop-color="#fff"/></linearGradient></defs>'
    b'<rect width="10" height="10" fill="url(#g)" data-x="1"/><text x="1" y="9">Hi</text></svg>'
)


def test_a_plain_drawing_is_kept():
    out = svgclean.clean(OK)
    assert out.startswith(b"<svg") and b"linearGradient" in out and b"url(#g)" in out
    assert b"data-x" not in out  # an attribute nobody draws with: left out
    assert svgclean.looks_like_svg(b'<?xml version="1.0"?>\n' + OK)


@pytest.mark.parametrize(
    "bad",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://x.example/a.png"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><use href="https://x.example/a.svg#b"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(https://x.example/a)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><style>rect{fill:red}</style></svg>',
        b'<!DOCTYPE svg [<!ENTITY a "x">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="javascript:x"/></svg>',
        b"<html><svg/></html>",
        b"<svg",
    ],
)
def test_anything_that_can_run_or_fetch_is_refused(bad):
    with pytest.raises(svgclean.Refused):
        svgclean.clean(bad)
