import pytest

from contour import ContourResult
from geometry import KeychainRequest, build_keychain


def center_notch() -> ContourResult:
    points = (
        (0, 0),
        (22, 0),
        (22, 5),
        (28, 5),
        (28, 0),
        (50, 0),
        (50, 50),
        (0, 50),
        (0, 0),
    )
    return ContourResult(
        50,
        50,
        "alpha",
        tuple((x / 50, y / 50) for x, y in points),
        b"",
    )


def test_tab_forms_one_broad_lobe_through_a_centered_notch():
    geometry = build_keychain(center_notch(), KeychainRequest(50, 50))

    assert geometry.neck_anchor_mm[0] == pytest.approx(25)
    assert geometry.contour.contains((16, 15))
    assert geometry.contour.contains((25, 18))
    assert not geometry.artwork_contour.contains((25, 2.5))
