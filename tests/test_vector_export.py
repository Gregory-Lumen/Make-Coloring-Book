from io import BytesIO
import base64
import builtins
import re

import pytest
from PIL import Image
from pypdf import PdfReader

from contour import ContourResult
from geometry import KeychainRequest, build_keychain
from layout import layout_keychain
from vector_export import CorruptArtworkError, export_layout, render_page_svg, svg_to_png


def png() -> bytes:
    output = BytesIO()
    Image.new("RGBA", (8, 8), (0, 0, 0, 0)).save(output, "PNG")
    return output.getvalue()


def test_svg_uses_exact_a4_mm_viewbox_and_transparent_artwork_on_white():
    contour = ContourResult(
        10, 10, "alpha", ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)), b""
    )
    geometry = build_keychain(contour, KeychainRequest(50, 50))
    layout = layout_keychain(geometry)
    svg = render_page_svg(layout.pages[0], artwork_bytes=png())

    assert 'width="210mm"' in svg
    assert 'height="297mm"' in svg
    assert 'viewBox="0 0 210 297"' in svg
    assert 'fill="white"' in svg
    assert "data:image/png;base64," in svg
    assert "<circle" in svg


def test_pdf_is_multipage_capable_and_keeps_vector_paths():
    contour = ContourResult(
        10, 10, "alpha", ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)), b""
    )
    geometry = build_keychain(contour, KeychainRequest(50, 50))
    result = export_layout(layout_keychain(geometry), artwork_bytes=png())
    pdf = PdfReader(BytesIO(result.pdf_bytes))

    assert len(pdf.pages) == 1
    assert float(pdf.pages[0].mediabox.width) == pytest.approx(210 / 25.4 * 72)
    assert float(pdf.pages[0].mediabox.height) == pytest.approx(297 / 25.4 * 72)
    assert b" m" in result.pdf_bytes
    assert b"/Subtype /Image" in result.pdf_bytes


def test_export_crops_artwork_to_the_subject_coordinate_bounds():
    artwork = BytesIO()
    Image.new("RGBA", (10, 10), (0, 0, 0, 255)).save(artwork, "PNG")
    contour = ContourResult(
        10,
        10,
        "alpha",
        ((0.2, 0.3), (0.8, 0.3), (0.8, 0.9), (0.2, 0.9), (0.2, 0.3)),
        b"",
    )
    geometry = build_keychain(contour, KeychainRequest(50, 50))

    svg = render_page_svg(
        layout_keychain(geometry).pages[0],
        artwork_bytes=artwork.getvalue(),
    )
    encoded = re.search(r"data:image/png;base64,([^\"']+)", svg)
    assert encoded is not None
    embedded = Image.open(BytesIO(base64.b64decode(encoded.group(1))))

    assert embedded.size == (6, 6)


def test_pdf_content_streams_use_six_operand_affine_matrices_for_artwork():
    contour = ContourResult(
        10, 10, "alpha", ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)), b""
    )
    geometry = build_keychain(contour, KeychainRequest(50, 50))
    result = export_layout(layout_keychain(geometry), artwork_bytes=png())
    page = PdfReader(BytesIO(result.pdf_bytes)).pages[0]
    tokens = page.get_contents().get_data().decode("ascii").split()
    matrices = []
    for index, token in enumerate(tokens):
        if token != "cm":
            continue
        operands = tokens[index - 6 : index]
        assert len(operands) == 6
        matrices.append(tuple(float(value) for value in operands))

    assert matrices
    assert matrices[0] == pytest.approx(
        (1, 0, 0, -1, 0, 297 / 25.4 * 72), abs=0.001
    )
    assert matrices[1] == pytest.approx(
        (
            50 / 25.4 * 72,
            0,
            0,
            -50 / 25.4 * 72,
            10 / 25.4 * 72,
            76 / 25.4 * 72,
        ),
        abs=0.001,
    )


def test_corrupt_artwork_is_rejected_before_export():
    contour = ContourResult(
        10, 10, "alpha", ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)), b""
    )
    geometry = build_keychain(contour, KeychainRequest(50, 50))
    with pytest.raises(CorruptArtworkError):
        export_layout(layout_keychain(geometry), artwork_bytes=b"not an image")


def test_pillow_preview_fallback_clips_artwork_and_clears_holes(monkeypatch):
    artwork = BytesIO()
    Image.new("RGBA", (4, 4), (0, 0, 0, 255)).save(artwork, "PNG")
    encoded = base64.b64encode(artwork.getvalue()).decode("ascii")
    svg = f"""
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">
        <rect width="20" height="20" fill="white"/>
        <clipPath id="cut"><path d="M 5 5 L 15 5 L 15 15 L 5 15 Z"/></clipPath>
        <image href="data:image/png;base64,{encoded}" x="0" y="0" width="20" height="20"
               clip-path="url(#cut)"/>
        <circle cx="10" cy="10" r="2" fill="white"/>
      </svg>
    """
    real_import = builtins.__import__

    def without_cairo(name, *args, **kwargs):
        if name == "cairosvg":
            raise ImportError("test fallback")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_cairo)
    preview = Image.open(BytesIO(svg_to_png(svg))).convert("RGB")

    assert preview.getpixel((4, 4)) == (255, 255, 255)
    assert preview.getpixel((28, 28)) == (0, 0, 0)
    assert preview.getpixel((40, 40)) == (255, 255, 255)
