from contour import ContourResult
from geometry import (
    ImpossibleStandeeError,
    KeychainRequest,
    StandeeRequest,
    build_keychain,
    build_standee,
    recommend_stand_count,
)
from layout import BodyOverflowError, layout_standee


def contour(points=((0, 0), (1, 0), (1, 1), (0, 1), (0, 0))):
    return ContourResult(100, 100, "alpha", tuple(points), b"")


def concave_contour(indent_x):
    return contour(
        (
            (0, 0),
            (1, 0),
            (1, 1),
            (0, 1),
            (0, 0.8),
            (indent_x, 0.8),
            (indent_x, 0.7),
            (0, 0.7),
            (0, 0),
        )
    )


def test_keychain_keeps_exact_artwork_size_and_adds_finished_tab():
    result = build_keychain(contour(), KeychainRequest(76.2, 70))

    assert (result.artwork_width_mm, result.artwork_height_mm) == (76.2, 70)
    assert (result.width_mm, result.height_mm) == (76.2, 86)
    assert result.artwork_bounds == (0, 16, 76.2, 70)
    assert result.hole.diameter_mm == 6
    assert result.hole.center_mm[1] + result.hole.envelope_radius_mm < result.artwork_bounds.y_mm
    assert result.contour.path[0] == result.contour.path[-1]


def test_keychain_maximum_applies_to_artwork_not_finished_tab():
    import pytest

    with pytest.raises(ValueError, match="76.2"):
        build_keychain(contour(), KeychainRequest(76.3, 50))
    finished = build_keychain(contour(), KeychainRequest(20, 20, 14, 4))
    assert finished.artwork_width_mm == 20
    assert finished.hole.diameter_mm == 14


def test_stand_recommendation_override_and_complementary_slot_width():
    assert recommend_stand_count(119.9) == 1
    assert recommend_stand_count(120) == 2
    one = build_standee(contour(), StandeeRequest(150, 140, stand_count=1))
    two = build_standee(contour(), StandeeRequest(150, 140, stand_count=2))

    assert one.stand_count == 1
    assert two.stand_count == 2
    assert two.slot_width_mm == 4
    assert all(slot.width_mm == two.feet[0].slot.width_mm for slot in two.slots)
    assert all(foot.slot.depth_mm == foot.height_mm / 2 for foot in two.feet)


def test_stand_rejects_impossible_body_and_layout_preserves_scale():
    import pytest

    with pytest.raises(ValueError):
        build_standee(contour(), StandeeRequest(15, 20))
    body = build_standee(contour(), StandeeRequest(180, 270, stand_count=2))
    result = layout_standee(body)
    assert result.orientation == "portrait"
    assert result.page_count == 2
    assert result.pages[0].pieces[0].width_mm == 180
    with pytest.raises(BodyOverflowError):
        layout_standee(build_standee(contour(), StandeeRequest(191, 278, stand_count=1)))


def test_stand_rejects_concavity_that_intrudes_into_the_slot_region():
    import pytest

    with pytest.raises(ImpossibleStandeeError, match="mating channel"):
        build_standee(
            concave_contour(0.55),
            StandeeRequest(100, 100, stand_count=1),
        )


def test_stand_accepts_concave_contour_for_one_or_two_nonintersecting_slots():
    for stand_count in (1, 2):
        result = build_standee(
            concave_contour(0.2),
            StandeeRequest(150, 140, stand_count=stand_count),
        )
        assert result.stand_count == stand_count
        assert len(result.slots) == stand_count
