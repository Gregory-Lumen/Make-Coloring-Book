from math import inf, nan

import pytest

import keychain_geometry
from contour import ContourResult
from geometry import (
    MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    MAX_KEYCHAIN_SAFE_WEB_MM,
    GeometryError,
    HoleGeometry,
    KeychainRequest,
    MeasuredContour,
    build_keychain,
    keychain_finished_dimensions,
)
from web.forms import FormValidationError, project_inputs


def square_contour() -> ContourResult:
    return ContourResult(
        64,
        64,
        "alpha",
        ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)),
        b"",
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("hole_diameter_mm", MAX_KEYCHAIN_HOLE_DIAMETER_MM + 1),
        ("hole_diameter_mm", 10**400),
        ("hole_diameter_mm", 1e308),
        ("hole_diameter_mm", inf),
        ("hole_diameter_mm", nan),
        ("safe_web_mm", MAX_KEYCHAIN_SAFE_WEB_MM + 1),
        ("safe_web_mm", 10**400),
        ("safe_web_mm", 1e308),
        ("safe_web_mm", inf),
        ("safe_web_mm", nan),
    ],
)
def test_public_request_rejects_invalid_hardware_values_before_raster(
    monkeypatch, field, value
):
    def allocation_was_reached(*args, **kwargs):
        raise AssertionError("oversized keychain values must fail before raster work")

    monkeypatch.setattr(keychain_geometry.Image, "new", allocation_was_reached)
    values = {"width_mm": 50, "height_mm": 50, field: value}
    with pytest.raises(GeometryError):
        KeychainRequest(**values)


@pytest.mark.parametrize(
    "value",
    [
        MAX_KEYCHAIN_HOLE_DIAMETER_MM + 1,
        inf,
        nan,
        10**400,
    ],
)
def test_public_hole_domain_rejects_invalid_diameter(value):
    with pytest.raises(GeometryError):
        HoleGeometry((1, 1), value, 2)


def test_hardware_limits_and_nominal_dimensions_accept_boundaries():
    request = KeychainRequest(
        50,
        50,
        MAX_KEYCHAIN_HOLE_DIAMETER_MM,
        MAX_KEYCHAIN_SAFE_WEB_MM,
    )
    expected = keychain_finished_dimensions(
        50,
        50,
        MAX_KEYCHAIN_HOLE_DIAMETER_MM,
        MAX_KEYCHAIN_SAFE_WEB_MM,
    )
    geometry = build_keychain(square_contour(), request)
    assert (geometry.width_mm, geometry.height_mm) == expected
    assert geometry.hole.center_mm[0] == pytest.approx(expected[0] / 2)
    assert geometry.tab_center_mm[0] == pytest.approx(expected[0] / 2)


def test_tab_and_hole_stay_centered_when_artwork_is_wider_than_tab():
    geometry = build_keychain(square_contour(), KeychainRequest(50, 50))
    assert geometry.hole.center_mm[0] == pytest.approx(25)
    assert geometry.tab_center_mm[0] == pytest.approx(25)
    assert geometry.neck_anchor_mm[0] == pytest.approx(25)


@pytest.mark.parametrize("size", [(50, 5), (5, 50), (0.1, 0.1)])
def test_rectangular_and_tiny_artwork_stays_inside_nominal_envelope(size):
    geometry = build_keychain(square_contour(), KeychainRequest(*size))
    expected = keychain_finished_dimensions(*size)
    assert geometry.contour.bounds == pytest.approx((0, 0, *expected))
    assert geometry.artwork_bounds.width_mm == pytest.approx(size[0])
    assert geometry.artwork_bounds.height_mm == pytest.approx(size[1])


def test_oversized_nominal_raster_is_rejected_before_image_allocation(monkeypatch):
    body = MeasuredContour(
        1,
        1,
        ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)),
    )

    def allocation_was_reached(*args, **kwargs):
        raise AssertionError("the hard raster cap must run before Image.new")

    monkeypatch.setattr(keychain_geometry.Image, "new", allocation_was_reached)
    with pytest.raises(GeometryError):
        keychain_geometry.union_tab_and_body(
            body,
            (1, 100),
            (100, 1),
            1,
            1,
            (0, 0, 2_000, 2_000),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("hole_diameter_mm", str(MAX_KEYCHAIN_HOLE_DIAMETER_MM + 1)),
        ("hole_diameter_mm", "Infinity"),
        ("hole_diameter_mm", "NaN"),
        ("safe_web_mm", str(MAX_KEYCHAIN_SAFE_WEB_MM + 1)),
        ("safe_web_mm", "Infinity"),
        ("safe_web_mm", "NaN"),
    ],
)
def test_server_form_rejects_hardware_values(field, value):
    data = {
        "project_type": "keychain",
        "prompt": "a square",
        "width_mm": "50",
        "height_mm": "50",
        "hole_diameter_mm": "6",
        "safe_web_mm": "2",
    }
    data[field] = value
    with pytest.raises(FormValidationError):
        project_inputs(data)
