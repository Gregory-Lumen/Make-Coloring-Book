"""Validation of printable birthday lock puzzle layout plans."""

from __future__ import annotations

from itertools import combinations

from .layout import (
    A4_LANDSCAPE,
    A4_PORTRAIT,
    HANDOUT_PUNCH_CENTER_FROM_TOP_IN,
    HANDOUT_PUNCH_CLEARANCE_IN,
    LOCK_PUNCH_CENTER_FROM_TOP_IN,
    LOCK_PUNCH_CLEARANCE_IN,
    LockTagsPlan,
    SymbolHandoutsPlan,
)


def _non_overlapping(rectangles) -> bool:
    return all(
        not first.overlaps(second) for first, second in combinations(rectangles, 2)
    )


def validate_lock_tags_plan(plan: LockTagsPlan) -> None:
    """Raise ValueError unless the lock-tag plan is printable and punch-safe."""

    if len(plan.pages) != 10:
        raise ValueError("lock-tags layout must contain ten pages")
    indices: list[int] = []
    for page in plan.pages:
        if page.size != A4_LANDSCAPE or len(page.units) != 3:
            raise ValueError("lock-tags layout must contain ten landscape pages of three units")
        if not _non_overlapping(tuple(unit.unit for unit in page.units)):
            raise ValueError("lock-tags layout contains overlapping units")
        for unit in page.units:
            if len(unit.symbol_slots) != 3 or len(unit.digit_slots) != 3:
                raise ValueError("lock-tag units must contain three symbol and digit slots")
            children = (
                unit.symbol_tag,
                unit.setup_strip,
                unit.clear_band,
                *unit.symbol_slots,
                *unit.digit_slots,
            )
            if not unit.unit.within(page.size) or not all(
                unit.unit.contains(piece) for piece in children
            ) or not unit.punch_guide.within_rect(unit.unit):
                raise ValueError("lock-tags layout contains an out-of-bounds placement")
            if (
                abs(
                    unit.punch_guide.center_y
                    - unit.unit.y
                    - LOCK_PUNCH_CENTER_FROM_TOP_IN
                )
                > 1e-9
            ):
                raise ValueError("lock-tags punch guide has the wrong top offset")
            if (
                unit.symbol_tag.overlaps(unit.setup_strip)
                or not _non_overlapping(unit.symbol_slots)
                or not _non_overlapping(unit.digit_slots)
                or any(
                    slot.overlaps(unit.clear_band)
                    for slot in (*unit.symbol_slots, *unit.digit_slots)
                )
                or not all(unit.symbol_tag.contains(slot) for slot in unit.symbol_slots)
                or not all(unit.setup_strip.contains(slot) for slot in unit.digit_slots)
                or not unit.clear_band.contains(
                    unit.punch_guide.clearance_box(LOCK_PUNCH_CLEARANCE_IN)
                )
            ):
                raise ValueError("lock-tags layout contains overlapping content")
            indices.append(unit.index)
    if sorted(indices) != list(range(30)):
        raise ValueError("lock-tags layout must index each lock exactly once")


def validate_symbol_handouts_plan(plan: SymbolHandoutsPlan) -> None:
    """Raise ValueError unless the handout plan is printable and punch-safe."""

    if len(plan.pages) != 3:
        raise ValueError("symbol-handouts layout must contain three pages")
    indices: list[int] = []
    for page in plan.pages:
        if page.size != A4_PORTRAIT or len(page.cards) != 10:
            raise ValueError("symbol-handouts layout must contain three portrait pages of ten cards")
        if not _non_overlapping(tuple(card.card for card in page.cards)):
            raise ValueError("symbol-handouts layout contains overlapping cards")
        for card in page.cards:
            children = (card.clear_band, card.symbol_box, card.digit_box)
            if not card.card.within(page.size) or not all(
                card.card.contains(piece) for piece in children
            ) or not card.punch_guide.within_rect(card.card):
                raise ValueError("symbol-handouts layout contains an out-of-bounds placement")
            if (
                abs(
                    card.punch_guide.center_y
                    - card.card.y
                    - HANDOUT_PUNCH_CENTER_FROM_TOP_IN
                )
                > 1e-9
            ):
                raise ValueError("symbol-handouts punch guide has the wrong top offset")
            if (
                card.symbol_box.overlaps(card.digit_box)
                or card.symbol_box.overlaps(card.clear_band)
                or card.digit_box.overlaps(card.clear_band)
                or not card.clear_band.contains(
                    card.punch_guide.clearance_box(HANDOUT_PUNCH_CLEARANCE_IN)
                )
                or not card.digit_box.y
                <= card.digit_baseline_y
                <= card.digit_box.bottom
            ):
                raise ValueError("symbol-handouts layout contains overlapping content")
            indices.append(card.index)
    if sorted(indices) != list(range(30)):
        raise ValueError("symbol-handouts layout must index each card exactly once")
