"""Inch-based placement plans for the birthday lock printouts.

The plans deliberately contain no PDF or image code.  Keeping the geometry in
inches makes it possible to validate the printable pieces without depending
on a renderer's unit conversion or page margins.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

A4_WIDTH_IN = 210 / 25.4
A4_HEIGHT_IN = 297 / 25.4
INCH = 1.0
LOCK_TAG_UNIT_WIDTH_IN = 3.0
LOCK_TAG_UNIT_HEIGHT_IN = 6.0
SYMBOL_TAG_WIDTH_IN = 2.0
SETUP_STRIP_WIDTH_IN = 1.0
LOCK_TAGS_PER_PAGE = 3
LOCK_TAG_PAGE_COUNT = 10
LOCK_TAG_COUNT = LOCK_TAGS_PER_PAGE * LOCK_TAG_PAGE_COUNT
HANDOUT_COLUMNS = 2
HANDOUT_ROWS = 5
HANDOUT_CARDS_PER_PAGE = HANDOUT_COLUMNS * HANDOUT_ROWS
HANDOUT_PAGE_COUNT = 3
HANDOUT_CARD_WIDTH_IN = 3.0
HANDOUT_CARD_HEIGHT_IN = 2.0
HANDOUT_COUNT = HANDOUT_CARDS_PER_PAGE * HANDOUT_PAGE_COUNT
PUNCH_GUIDE_RADIUS_IN = 0.08
LOCK_PUNCH_CENTER_FROM_TOP_IN = 0.75
LOCK_PUNCH_CLEARANCE_IN = 0.12
HANDOUT_PUNCH_CENTER_FROM_TOP_IN = 0.5
HANDOUT_PUNCH_CLEARANCE_IN = 0.06


@dataclass(frozen=True)
class PageSize:
    width: float
    height: float


A4_PORTRAIT = PageSize(A4_WIDTH_IN, A4_HEIGHT_IN)
A4_LANDSCAPE = PageSize(A4_HEIGHT_IN, A4_WIDTH_IN)


@dataclass(frozen=True)
class Rect:
    """A rectangle expressed in inches from the page's top-left corner."""

    x: float
    y: float
    width: float
    height: float

    def __post_init__(self) -> None:
        if not all(isfinite(value) for value in (self.x, self.y, self.width, self.height)):
            raise ValueError("rectangle coordinates must be finite")
        if self.width < 0 or self.height < 0:
            raise ValueError("rectangle dimensions cannot be negative")

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def within(self, page: PageSize, *, tolerance: float = 1e-9) -> bool:
        return (
            self.x >= -tolerance
            and self.y >= -tolerance
            and self.right <= page.width + tolerance
            and self.bottom <= page.height + tolerance
        )

    def contains(self, other: Rect, *, tolerance: float = 1e-9) -> bool:
        return (
            other.x >= self.x - tolerance
            and other.y >= self.y - tolerance
            and other.right <= self.right + tolerance
            and other.bottom <= self.bottom + tolerance
        )

    def overlaps(self, other: Rect, *, tolerance: float = 1e-9) -> bool:
        return (
            min(self.right, other.right) - max(self.x, other.x) > tolerance
            and min(self.bottom, other.bottom) - max(self.y, other.y) > tolerance
        )


@dataclass(frozen=True)
class PunchGuide:
    center_x: float
    center_y: float
    radius: float = PUNCH_GUIDE_RADIUS_IN

    def within(self, page: PageSize, *, tolerance: float = 1e-9) -> bool:
        return (
            self.radius >= 0
            and self.center_x - self.radius >= -tolerance
            and self.center_y - self.radius >= -tolerance
            and self.center_x + self.radius <= page.width + tolerance
            and self.center_y + self.radius <= page.height + tolerance
        )

    def within_rect(self, container: Rect, *, tolerance: float = 1e-9) -> bool:
        return container.contains(
            self.clearance_box(0), tolerance=tolerance
        )

    def clearance_box(self, clearance: float) -> Rect:
        if clearance < 0:
            raise ValueError("punch clearance cannot be negative")
        extent = self.radius + clearance
        return Rect(
            self.center_x - extent,
            self.center_y - extent,
            2 * extent,
            2 * extent,
        )


@dataclass(frozen=True)
class LockTagUnit:
    index: int
    unit: Rect
    symbol_tag: Rect
    setup_strip: Rect
    separator_x: float
    punch_guide: PunchGuide
    clear_band: Rect
    symbol_slots: tuple[Rect, Rect, Rect]
    digit_slots: tuple[Rect, Rect, Rect]


@dataclass(frozen=True)
class LockTagsPage:
    number: int
    size: PageSize
    units: tuple[LockTagUnit, LockTagUnit, LockTagUnit]


@dataclass(frozen=True)
class LockTagsPlan:
    pages: tuple[LockTagsPage, ...]


@dataclass(frozen=True)
class SymbolHandoutCard:
    index: int
    card: Rect
    punch_guide: PunchGuide
    clear_band: Rect
    symbol_box: Rect
    digit_box: Rect
    digit_baseline_y: float


@dataclass(frozen=True)
class SymbolHandoutsPage:
    number: int
    size: PageSize
    cards: tuple[SymbolHandoutCard, ...]


@dataclass(frozen=True)
class SymbolHandoutsPlan:
    pages: tuple[SymbolHandoutsPage, ...]


def _lock_tag_unit(index: int, x: float, y: float) -> LockTagUnit:
    unit = Rect(x, y, LOCK_TAG_UNIT_WIDTH_IN, LOCK_TAG_UNIT_HEIGHT_IN)
    symbol_tag = Rect(x, y, SYMBOL_TAG_WIDTH_IN, LOCK_TAG_UNIT_HEIGHT_IN)
    setup_strip = Rect(x + SYMBOL_TAG_WIDTH_IN, y, SETUP_STRIP_WIDTH_IN, LOCK_TAG_UNIT_HEIGHT_IN)
    slot_height = (LOCK_TAG_UNIT_HEIGHT_IN - 1 * INCH) / 3
    symbol_slots = tuple(
        Rect(x + 0.12, y + 1 + slot_height * slot, 1.76, slot_height)
        for slot in range(3)
    )
    digit_slots = tuple(
        Rect(x + SYMBOL_TAG_WIDTH_IN, y + 1 + slot_height * slot, SETUP_STRIP_WIDTH_IN, slot_height)
        for slot in range(3)
    )
    return LockTagUnit(
        index=index,
        unit=unit,
        symbol_tag=symbol_tag,
        setup_strip=setup_strip,
        separator_x=setup_strip.x,
        punch_guide=PunchGuide(x + 1, y + LOCK_PUNCH_CENTER_FROM_TOP_IN),
        clear_band=Rect(x, y + 0.55, SYMBOL_TAG_WIDTH_IN, 0.4 * INCH),
        symbol_slots=symbol_slots,  # type: ignore[arg-type]
        digit_slots=digit_slots,  # type: ignore[arg-type]
    )


def make_lock_tags_plan() -> LockTagsPlan:
    """Return the fixed ten-page, thirty-unit lock-tag geometry."""

    page = A4_LANDSCAPE
    left = (page.width - LOCK_TAG_UNIT_WIDTH_IN * LOCK_TAGS_PER_PAGE) / 2
    top = (page.height - LOCK_TAG_UNIT_HEIGHT_IN) / 2
    pages: list[LockTagsPage] = []
    for page_number in range(LOCK_TAG_PAGE_COUNT):
        units = tuple(
            _lock_tag_unit(
                page_number * LOCK_TAGS_PER_PAGE + column,
                left + column * LOCK_TAG_UNIT_WIDTH_IN,
                top,
            )
            for column in range(LOCK_TAGS_PER_PAGE)
        )
        pages.append(LockTagsPage(page_number + 1, page, units))  # type: ignore[arg-type]
    return LockTagsPlan(tuple(pages))


def _handout_card(index: int, x: float, y: float) -> SymbolHandoutCard:
    card = Rect(x, y, HANDOUT_CARD_WIDTH_IN, HANDOUT_CARD_HEIGHT_IN)
    symbol_box = Rect(x + 0.05, y + 0.65, 1.98, 1.32)
    digit_box = Rect(x + 2.14, y + 1.12, 0.74, 0.72)
    return SymbolHandoutCard(
        index=index,
        card=card,
        punch_guide=PunchGuide(x + 1.5, y + HANDOUT_PUNCH_CENTER_FROM_TOP_IN),
        clear_band=Rect(x, y + 0.36, HANDOUT_CARD_WIDTH_IN, 0.28),
        symbol_box=symbol_box,
        digit_box=digit_box,
        digit_baseline_y=y + 1.68,
    )


def make_symbol_handouts_plan() -> SymbolHandoutsPlan:
    """Return the fixed three-page, thirty-card handout geometry."""

    page = A4_PORTRAIT
    left = (page.width - HANDOUT_COLUMNS * HANDOUT_CARD_WIDTH_IN) / 2
    top = (page.height - HANDOUT_ROWS * HANDOUT_CARD_HEIGHT_IN) / 2
    pages: list[SymbolHandoutsPage] = []
    for page_number in range(HANDOUT_PAGE_COUNT):
        cards = tuple(
            _handout_card(
                page_number * HANDOUT_COLUMNS * HANDOUT_ROWS + row * HANDOUT_COLUMNS + column,
                left + column * HANDOUT_CARD_WIDTH_IN,
                top + row * HANDOUT_CARD_HEIGHT_IN,
            )
            for row in range(HANDOUT_ROWS)
            for column in range(HANDOUT_COLUMNS)
        )
        pages.append(SymbolHandoutsPage(page_number + 1, page, cards))  # type: ignore[arg-type]
    return SymbolHandoutsPlan(tuple(pages))


# Short aliases make the geometry convenient for callers while retaining one
# implementation for each exact plan.
lock_tags_plan = make_lock_tags_plan
symbol_handouts_plan = make_symbol_handouts_plan
build_lock_tags_plan = make_lock_tags_plan
build_symbol_handouts_plan = make_symbol_handouts_plan
