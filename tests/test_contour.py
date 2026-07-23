from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from contour import (
    ContourExtractor,
    CorruptImageError,
    EdgeClippedSubjectError,
    EmptySubjectError,
    FragmentedSubjectError,
    InvalidContourOptionsError,
    TinySubjectError,
)


def make_image(mode: str, rectangles: list[tuple[int, int, int, int]]) -> bytes:
    background = (0, 0, 0, 0) if mode == "RGBA" else "white"
    image = Image.new(mode, (100, 80), background)
    draw = ImageDraw.Draw(image)
    for rectangle in rectangles:
        draw.rectangle(rectangle, fill=(0, 0, 0, 255) if mode == "RGBA" else "black")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_alpha_and_opaque_white_modes_return_closed_external_paths():
    alpha = ContourExtractor().extract(
        make_image("RGBA", [(20, 20, 70, 60)]), isolation_mode="alpha"
    )
    white = ContourExtractor().extract(
        make_image("RGB", [(20, 20, 70, 60)]), isolation_mode="opaque-white"
    )

    assert alpha.path[0] == alpha.path[-1]
    assert alpha.path == white.path
    assert alpha.to_dict()["mask_png_base64"]


def test_a_few_subject_components_get_one_enclosing_contour():
    result = ContourExtractor().extract(
        make_image("RGBA", [(20, 20, 40, 60), (50, 30, 70, 60)])
    )

    assert result.path[0] == result.path[-1]
    assert min(x for x, _ in result.path) == pytest.approx(0.2)
    assert max(x for x, _ in result.path) == pytest.approx(0.71)


def test_padding_expands_and_simplification_is_configurable():
    image = make_image("RGBA", [(20, 20, 70, 60)])
    base = ContourExtractor().extract(image, padding=0)
    padded = ContourExtractor().extract(image, padding=0.05)

    assert min(point[0] for point in padded.path) < min(point[0] for point in base.path)
    assert len(ContourExtractor().extract(image, simplify_tolerance=0.5).path) <= len(base.path)


def test_padding_is_constrained_to_image_bounds_after_subject_validation():
    image = make_image("RGBA", [(2, 2, 10, 10)])

    result = ContourExtractor().extract(image, padding=1.0)

    assert all(0 <= coordinate <= 1 for point in result.path for coordinate in point)
    assert result.path[0] == result.path[-1]


@pytest.mark.parametrize("isolation_mode", ["", "invalid"])
def test_supplied_invalid_isolation_modes_raise_domain_errors(isolation_mode):
    with pytest.raises(InvalidContourOptionsError):
        ContourExtractor().extract(
            make_image("RGBA", [(20, 20, 70, 60)]),
            isolation_mode=isolation_mode,
        )


@pytest.mark.parametrize(
    ("control", "value"),
    [("simplify_tolerance", -0.1), ("simplify_tolerance", 1.1), ("padding", -0.1), ("padding", 1.1)],
)
def test_numeric_contour_controls_have_normalized_bounds(control, value):
    with pytest.raises(InvalidContourOptionsError):
        ContourExtractor().extract(
            make_image("RGBA", [(20, 20, 70, 60)]),
            **{control: value},
        )


def test_empty_clipped_fragmented_tiny_and_corrupt_inputs_fail_loudly():
    with pytest.raises(EmptySubjectError):
        ContourExtractor().extract(make_image("RGBA", []))
    with pytest.raises(EdgeClippedSubjectError):
        ContourExtractor().extract(make_image("RGBA", [(0, 10, 30, 30)]))
    with pytest.raises(FragmentedSubjectError):
        with_many = [(x, 20, x + 1, 21) for x in range(5, 95, 4)]
        ContourExtractor().extract(make_image("RGBA", with_many))
    with pytest.raises(TinySubjectError):
        ContourExtractor().extract(make_image("RGBA", [(49, 39, 50, 40)]))
    with pytest.raises(CorruptImageError):
        ContourExtractor().extract(b"corrupt image")
