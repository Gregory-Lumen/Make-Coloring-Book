from contour import ContourResult
from geometry import (
    KeychainRequest,
    StandeeRequest,
    build_keychain,
    build_standee,
    recommend_stand_count,
)
from layout import BodyOverflowError, layout_standee
from standee_base import polygon_centroid_x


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


def test_stand_recommendation_and_two_strip_assemblies():
    assert recommend_stand_count(100) == 1
    assert recommend_stand_count(100.1) == 2
    one = build_standee(contour(), StandeeRequest(80, 140, stand_count=1))
    two = build_standee(contour(), StandeeRequest(150, 140, stand_count=2))

    assert one.stand_count == 1
    assert two.stand_count == 2
    assert len(one.slots) == 2
    assert len(one.strips) == 2
    assert len(two.slots) == 4
    assert len(two.strips) == 4
    assert two.slot_width_mm > 4
    assert two.rear_slot_width_mm > two.slot_width_mm
    assert all(slot.width_mm == two.strips[0].slots[0].width_mm for slot in two.slots)
    assert all(
        slot.depth_mm == strip.height_mm / 2
        for strip in two.strips
        for slot in strip.slots
    )
    assert {strip.slots[1].opening for strip in one.strips} == {"top", "bottom"}


def test_standee_body_has_one_perfectly_flat_bottom_edge():
    result = build_standee(
        concave_contour(0.2),
        StandeeRequest(80, 140),
    )
    bottom = {
        point
        for point in result.contour.path
        if point[1] == result.contour.height_mm
    }

    assert len(bottom) == 2
    assert len({x for x, _ in bottom}) == 2


def test_stand_extends_narrow_body_and_layout_preserves_scale():
    import pytest

    narrow = build_standee(contour(), StandeeRequest(15, 20))
    assert narrow.artwork_width_mm == 15
    assert narrow.contour.width_mm > narrow.artwork_width_mm
    body = build_standee(contour(), StandeeRequest(170, 260, stand_count=2))
    result = layout_standee(body)
    assert result.orientation == "portrait"
    assert result.page_count == 2
    assert body.artwork_width_mm == 170
    assert result.pages[0].pieces[0].width_mm == body.contour.width_mm
    with pytest.raises(BodyOverflowError):
        layout_standee(build_standee(contour(), StandeeRequest(191, 278, stand_count=1)))


def test_flat_base_supports_concave_bodies_with_one_or_two_stands():
    for stand_count in (1, 2):
        result = build_standee(
            concave_contour(0.2),
            StandeeRequest(150, 140, stand_count=stand_count),
        )
        assert result.stand_count == stand_count
        assert len(result.slots) == stand_count * 2
        assert len(result.strips) == stand_count * 2


def test_single_stand_balances_slots_on_finished_body_and_preserves_artwork():
    import pytest

    asymmetric = contour(
        (
            (0.35, 0),
            (1, 0),
            (1, 1),
            (0.55, 1),
            (0.48, 0.85),
            (0, 0.25),
            (0.35, 0),
        )
    )
    result = build_standee(
        asymmetric,
        StandeeRequest(80, 140, stand_count=1, minimum_material_mm=3),
    )

    slot_midpoint = sum(slot.center_x_mm for slot in result.slots) / 2
    assert slot_midpoint == pytest.approx(
        polygon_centroid_x(result.contour.path),
        abs=0.02,
    )

    bottom_x = [
        x
        for x, y in result.contour.path
        if y == result.contour.height_mm
    ]
    assert min(slot.left_mm for slot in result.slots) >= min(bottom_x) + 3
    assert max(slot.right_mm for slot in result.slots) <= max(bottom_x) - 3
    assert result.artwork_contour.width_mm == 80
    artwork_x = [x for x, _ in result.artwork_clip_path]
    assert max(artwork_x) - min(artwork_x) == pytest.approx(80)
    assert all(
        result.contour.contains(point)
        for point in result.artwork_clip_path
    )


def test_standee_border_margin_expands_cut_body_without_scaling_artwork():
    narrow_margin = build_standee(
        contour(),
        StandeeRequest(80, 140, border_margin_mm=3),
    )
    wide_margin = build_standee(
        contour(),
        StandeeRequest(80, 140, border_margin_mm=9),
    )

    assert wide_margin.contour.width_mm > narrow_margin.contour.width_mm
    assert wide_margin.contour.height_mm > narrow_margin.contour.height_mm
    assert wide_margin.artwork_width_mm == narrow_margin.artwork_width_mm == 80
