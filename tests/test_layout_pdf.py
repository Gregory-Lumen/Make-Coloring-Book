from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader

from birthday_lock_puzzle.layout import (
    A4_HEIGHT_IN,
    A4_LANDSCAPE,
    A4_PORTRAIT,
    A4_WIDTH_IN,
    HANDOUT_PUNCH_CENTER_FROM_TOP_IN,
    HANDOUT_PUNCH_CLEARANCE_IN,
    LOCK_PUNCH_CENTER_FROM_TOP_IN,
    LOCK_PUNCH_CLEARANCE_IN,
    make_lock_tags_plan,
    make_symbol_handouts_plan,
)
from birthday_lock_puzzle.pdf import (
    LockTagInput,
    SymbolHandoutInput,
    render_lock_tags_pdf,
    render_symbol_handouts_pdf,
)


@pytest.fixture
def fixture_images(tmp_path: Path) -> tuple[Path, Path, Path]:
    paths = []
    for number in range(3):
        image = Image.new("1", (32, 32), 1)
        draw = ImageDraw.Draw(image)
        draw.rectangle((4 + number, 4, 27, 27), outline=0, width=2)
        draw.line((4, 4 + number * 8, 27, 4 + number * 8), fill=0, width=2)
        path = tmp_path / f"symbol-{number}.png"
        image.save(path)
        paths.append(path)
    return tuple(paths)  # type: ignore[return-value]


def test_layouts_are_exactly_a4_and_in_bounds() -> None:
    lock_plan = make_lock_tags_plan()
    assert len(lock_plan.pages) == 10
    assert all(page.size == A4_LANDSCAPE for page in lock_plan.pages)
    assert all(len(page.units) == 3 for page in lock_plan.pages)
    assert all(
        piece.within(A4_LANDSCAPE)
        for page in lock_plan.pages
        for unit in page.units
        for piece in (unit.unit, unit.symbol_tag, unit.setup_strip, unit.clear_band, *unit.symbol_slots, *unit.digit_slots)
    )
    assert all(
        unit.punch_guide.within(A4_LANDSCAPE)
        for page in lock_plan.pages
        for unit in page.units
    )
    assert all(
        unit.punch_guide.center_y - unit.unit.y
        == pytest.approx(LOCK_PUNCH_CENTER_FROM_TOP_IN)
        and unit.clear_band.contains(
            unit.punch_guide.clearance_box(LOCK_PUNCH_CLEARANCE_IN)
        )
        and all(unit.unit.contains(slot) for slot in (*unit.symbol_slots, *unit.digit_slots))
        and all(unit.symbol_tag.contains(slot) for slot in unit.symbol_slots)
        and all(unit.setup_strip.contains(slot) for slot in unit.digit_slots)
        and not any(
            slot.overlaps(unit.clear_band)
            for slot in (*unit.symbol_slots, *unit.digit_slots)
        )
        for page in lock_plan.pages
        for unit in page.units
    )
    assert all(
        unit.symbol_tag.width == 2
        and unit.symbol_tag.height == 6
        and unit.setup_strip.width == 1
        and unit.setup_strip.height == 6
        and unit.separator_x == unit.setup_strip.x
        for page in lock_plan.pages
        for unit in page.units
    )

    handout_plan = make_symbol_handouts_plan()
    assert len(handout_plan.pages) == 3
    assert all(page.size == A4_PORTRAIT for page in handout_plan.pages)
    assert all(len(page.cards) == 10 for page in handout_plan.pages)
    assert all(
        piece.within(A4_PORTRAIT)
        for page in handout_plan.pages
        for card in page.cards
        for piece in (card.card, card.clear_band, card.symbol_box, card.digit_box)
    )
    assert all(
        card.punch_guide.within(A4_PORTRAIT)
        for page in handout_plan.pages
        for card in page.cards
    )
    assert all(
        card.punch_guide.center_y - card.card.y
        == pytest.approx(HANDOUT_PUNCH_CENTER_FROM_TOP_IN)
        and card.clear_band.contains(
            card.punch_guide.clearance_box(HANDOUT_PUNCH_CLEARANCE_IN)
        )
        and card.card.contains(card.symbol_box)
        and card.card.contains(card.digit_box)
        and not card.symbol_box.overlaps(card.digit_box)
        and not card.symbol_box.overlaps(card.clear_band)
        and not card.digit_box.overlaps(card.clear_band)
        for page in handout_plan.pages
        for card in page.cards
    )
    first_unit = lock_plan.pages[0].units[0]
    assert first_unit.unit.x == pytest.approx((A4_LANDSCAPE.width - 9) / 2)
    assert first_unit.unit.y == pytest.approx((A4_LANDSCAPE.height - 6) / 2)
    assert first_unit.symbol_tag.width == 2
    assert first_unit.setup_strip.x == pytest.approx(first_unit.unit.x + 2)
    assert tuple(slot.y for slot in first_unit.symbol_slots) == pytest.approx(
        tuple(first_unit.unit.y + 1 + index * (5 / 3) for index in range(3))
    )
    first_card = handout_plan.pages[0].cards[0]
    assert first_card.card.x == pytest.approx((A4_PORTRAIT.width - 6) / 2)
    assert first_card.card.y == pytest.approx((A4_PORTRAIT.height - 10) / 2)
    assert first_card.card.width == 3
    assert first_card.card.height == 2
    assert first_card.symbol_box.x - first_card.card.x == pytest.approx(0.05)
    assert first_card.symbol_box.y - first_card.card.y == pytest.approx(0.65)
    assert first_card.symbol_box.width == pytest.approx(1.98)
    assert first_card.symbol_box.height == pytest.approx(1.32)
    assert first_card.digit_box.width == pytest.approx(0.74)


def test_pdf_rejects_handout_content_overlapping_punch_clearance(
    fixture_images: tuple[Path, Path, Path], tmp_path: Path
) -> None:
    cards = [
        SymbolHandoutInput(fixture_images[index % 3], str(index % 10))
        for index in range(30)
    ]
    plan = make_symbol_handouts_plan()
    first_page = plan.pages[0]
    first_card = first_page.cards[0]
    invalid_card = replace(first_card, symbol_box=first_card.clear_band)
    invalid_page = replace(
        first_page, cards=(invalid_card, *first_page.cards[1:])
    )
    invalid_plan = replace(plan, pages=(invalid_page, *plan.pages[1:]))

    with pytest.raises(ValueError, match="overlapping content"):
        render_symbol_handouts_pdf(tmp_path / "handouts.pdf", cards, plan=invalid_plan)


def test_pdf_page_counts_and_media_boxes(fixture_images: tuple[Path, Path, Path], tmp_path: Path) -> None:
    locks = [LockTagInput(fixture_images, ("1", "2", "3")) for _ in range(30)]
    cards = [
        SymbolHandoutInput(fixture_images[index % 3], str(index % 10))
        for index in range(30)
    ]
    lock_path = tmp_path / "lock-tags.pdf"
    handout_path = tmp_path / "symbol-handouts.pdf"

    render_lock_tags_pdf(lock_path, locks)
    render_symbol_handouts_pdf(handout_path, cards)

    lock_reader = PdfReader(lock_path)
    assert len(lock_reader.pages) == 10
    lock_box = lock_reader.pages[0].mediabox
    assert float(lock_box.width) == pytest.approx(A4_HEIGHT_IN * 72, abs=0.02)
    assert float(lock_box.height) == pytest.approx(A4_WIDTH_IN * 72, abs=0.02)

    handout_reader = PdfReader(handout_path)
    assert len(handout_reader.pages) == 3
    handout_box = handout_reader.pages[0].mediabox
    assert float(handout_box.width) == pytest.approx(A4_WIDTH_IN * 72, abs=0.02)
    assert float(handout_box.height) == pytest.approx(A4_HEIGHT_IN * 72, abs=0.02)


def test_pdf_embeds_mode_one_images_and_fixed_metadata(
    fixture_images: tuple[Path, Path, Path], tmp_path: Path
) -> None:
    cards = [
        SymbolHandoutInput(fixture_images[index % 3], str(index % 10))
        for index in range(30)
    ]
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    render_symbol_handouts_pdf(first, cards)
    render_symbol_handouts_pdf(second, cards)

    assert first.read_bytes() == second.read_bytes()
    reader = PdfReader(first)
    assert reader.metadata is not None
    assert reader.metadata.creation_date is not None
    assert reader.metadata.creation_date.year == 2000
    image_objects = []
    for page in reader.pages:
        resources = page.get("/Resources", {})
        xobjects = resources.get("/XObject", {})
        for reference in xobjects.values():
            image = reference.get_object()
            if image.get("/Subtype") == "/Image":
                image_objects.append(image)
    # fpdf2 reuses each of the three fixture images on every page.
    assert len(image_objects) == 9
    assert all(image.get("/BitsPerComponent") == 1 for image in image_objects)


def test_pdf_renderers_reject_untyped_records(
    fixture_images: tuple[Path, Path, Path], tmp_path: Path
) -> None:
    with pytest.raises(TypeError, match="LockTagInput"):
        render_lock_tags_pdf(
            tmp_path / "locks.pdf",
            [{"symbols": fixture_images, "digits": ("1", "2", "3")}] * 30,  # type: ignore[list-item]
        )
