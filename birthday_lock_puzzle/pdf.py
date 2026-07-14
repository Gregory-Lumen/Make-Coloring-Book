"""Deterministic fpdf2 renderers for the birthday lock printouts."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

from fpdf import FPDF

from .layout import (
    A4_LANDSCAPE,
    A4_PORTRAIT,
    LockTagUnit,
    LockTagsPlan,
    SymbolHandoutCard,
    SymbolHandoutsPlan,
    make_lock_tags_plan,
    make_symbol_handouts_plan,
)

FIXED_PDF_TIMESTAMP = datetime(2000, 1, 1, tzinfo=timezone.utc)
LINE_WIDTH_IN = 0.01
PUNCH_LINE_WIDTH_IN = 0.008

ImageSource = Any


@dataclass(frozen=True)
class LockTagInput:
    """The three symbol images and setup digits belonging to one lock."""

    symbols: tuple[ImageSource, ImageSource, ImageSource]
    digits: tuple[str, str, str]

    def __post_init__(self) -> None:
        if len(self.symbols) != 3 or len(self.digits) != 3:
            raise ValueError("each lock must contain exactly three symbols and digits")
        for digit in self.digits:
            _digit(digit)


@dataclass(frozen=True)
class SymbolHandoutInput:
    image: ImageSource
    digit: str

    def __post_init__(self) -> None:
        _digit(self.digit)


def _field(value: Any, names: tuple[str, ...]) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return None
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return None


def _digit(value: Any) -> str:
    text = str(value)
    if not isinstance(value, str) or len(text) != 1 or text not in "0123456789":
        raise ValueError(f"expected one ASCII setup digit, got {value!r}")
    return text


def _symbol_image(value: Any) -> Any:
    image = _field(
        value,
        ("image", "image_path", "normalized_path", "path", "asset", "file"),
    )
    return value if image is None else image


def _normalize_lock(value: Any) -> LockTagInput:
    if isinstance(value, LockTagInput):
        return value

    symbols = _field(value, ("symbols", "symbol_images", "artwork"))
    digits = _field(value, ("digits", "code", "combination", "setup_digits"))
    if symbols is None:
        if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
            raise TypeError("each lock must provide three symbols and three digits")
        entries = list(value)
        if len(entries) != 3:
            raise ValueError("each lock must contain exactly three symbol entries")
        entry_digits: list[str] = []
        images: list[Any] = []
        for entry in entries:
            if isinstance(entry, Sequence) and not isinstance(entry, (str, bytes, bytearray)):
                if len(entry) != 2:
                    raise ValueError("symbol entries must be (image, digit) pairs")
                images.append(_symbol_image(entry[0]))
                entry_digits.append(_digit(entry[1]))
            else:
                image = _symbol_image(entry)
                item_digit = _field(entry, ("digit", "value", "number"))
                if item_digit is None:
                    raise ValueError("each symbol entry needs a digit")
                images.append(image)
                entry_digits.append(_digit(item_digit))
        return LockTagInput(tuple(images), tuple(entry_digits))  # type: ignore[arg-type]

    symbols = list(symbols)
    if len(symbols) != 3:
        raise ValueError("each lock must contain exactly three symbols")
    images = tuple(_symbol_image(symbol) for symbol in symbols)
    if digits is None:
        digits = [_field(symbol, ("digit", "value", "number")) for symbol in symbols]
    digits = tuple(_digit(item) for item in digits)
    if len(digits) != 3:
        raise ValueError("each lock must contain exactly three digits")
    return LockTagInput(images, digits)  # type: ignore[arg-type]


def _normalize_handout(value: Any) -> SymbolHandoutInput:
    if isinstance(value, SymbolHandoutInput):
        return value
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        if len(value) != 2:
            raise ValueError("handout entries must be (image, digit) pairs")
        return SymbolHandoutInput(_symbol_image(value[0]), _digit(value[1]))
    image = _field(
        value,
        ("image", "image_path", "normalized_path", "path", "asset", "file", "symbol"),
    )
    digit = _field(value, ("digit", "value", "number"))
    if image is None or digit is None:
        raise TypeError("each handout must provide an image and a digit")
    return SymbolHandoutInput(image, _digit(digit))


def _prepare_pdf(width: float, height: float, title: str) -> FPDF:
    pdf = FPDF(orientation="P", unit="in", format=(width, height))
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    pdf.set_creation_date(FIXED_PDF_TIMESTAMP)
    pdf.set_title(title)
    pdf.set_author("Birthday Lock Puzzle")
    pdf.set_subject(title)
    pdf.set_creator("birthday_lock_puzzle")
    pdf.set_producer("birthday_lock_puzzle")
    pdf.set_keywords("birthday, lock, puzzle")
    pdf.set_compression(False)
    return pdf


def _add_page(pdf: FPDF) -> None:
    pdf.add_page()
    pdf.set_xy(0, 0)
    pdf.set_line_width(LINE_WIDTH_IN)
    pdf.set_draw_color(0, 0, 0)
    pdf.set_text_color(0, 0, 0)


def _validate_lock_plan(plan: LockTagsPlan) -> None:
    if len(plan.pages) != 10:
        raise ValueError("lock-tags layout must contain ten pages")
    indices: list[int] = []
    for page in plan.pages:
        if page.size != A4_LANDSCAPE or len(page.units) != 3:
            raise ValueError("lock-tags layout must contain ten landscape pages of three units")
        for unit in page.units:
            if len(unit.symbol_slots) != 3 or len(unit.digit_slots) != 3:
                raise ValueError("lock-tag units must contain three symbol and digit slots")
            if not all(
                piece.within(page.size)
                for piece in (
                    unit.unit,
                    unit.symbol_tag,
                    unit.setup_strip,
                    unit.clear_band,
                    *unit.symbol_slots,
                    *unit.digit_slots,
                )
            ) or not unit.punch_guide.within(page.size):
                raise ValueError("lock-tags layout contains an out-of-bounds placement")
            indices.append(unit.index)
    if sorted(indices) != list(range(30)):
        raise ValueError("lock-tags layout must index each lock exactly once")


def _validate_handout_plan(plan: SymbolHandoutsPlan) -> None:
    if len(plan.pages) != 3:
        raise ValueError("symbol-handouts layout must contain three pages")
    indices: list[int] = []
    for page in plan.pages:
        if page.size != A4_PORTRAIT or len(page.cards) != 10:
            raise ValueError("symbol-handouts layout must contain three portrait pages of ten cards")
        for card in page.cards:
            if not all(
                piece.within(page.size)
                for piece in (card.card, card.clear_band, card.symbol_box, card.digit_box)
            ) or not card.punch_guide.within(page.size):
                raise ValueError("symbol-handouts layout contains an out-of-bounds placement")
            indices.append(card.index)
    if sorted(indices) != list(range(30)):
        raise ValueError("symbol-handouts layout must index each card exactly once")


def _draw_punch_guide(pdf: FPDF, center_x: float, center_y: float, radius: float) -> None:
    pdf.set_line_width(PUNCH_LINE_WIDTH_IN)
    pdf.ellipse(center_x - radius, center_y - radius, 2 * radius, 2 * radius)
    pdf.set_line_width(LINE_WIDTH_IN)


def _draw_digit(pdf: FPDF, digit: str, box_x: float, box_y: float, box_width: float, baseline_y: float) -> None:
    pdf.set_font("Helvetica", "B", 44)
    width = pdf.get_string_width(digit)
    pdf.text(box_x + (box_width - width) / 2, baseline_y, digit)


def _draw_lock_unit(pdf: FPDF, unit: LockTagUnit, lock: LockTagInput) -> None:
    pdf.rect(unit.unit.x, unit.unit.y, unit.unit.width, unit.unit.height)
    pdf.line(unit.separator_x, unit.unit.y, unit.separator_x, unit.unit.bottom)
    _draw_punch_guide(
        pdf,
        unit.punch_guide.center_x,
        unit.punch_guide.center_y,
        unit.punch_guide.radius,
    )
    for image, symbol_box, digit_box, digit in zip(
        lock.symbols, unit.symbol_slots, unit.digit_slots, lock.digits
    ):
        pdf.image(
            image,
            x=symbol_box.x,
            y=symbol_box.y,
            w=symbol_box.width,
            h=symbol_box.height,
            keep_aspect_ratio=True,
        )
        _draw_digit(
            pdf,
            digit,
            digit_box.x,
            digit_box.y,
            digit_box.width,
            digit_box.y + 0.98,
        )


def _draw_handout_card(pdf: FPDF, card: SymbolHandoutCard, handout: SymbolHandoutInput) -> None:
    pdf.rect(card.card.x, card.card.y, card.card.width, card.card.height)
    _draw_punch_guide(
        pdf,
        card.punch_guide.center_x,
        card.punch_guide.center_y,
        card.punch_guide.radius,
    )
    pdf.image(
        handout.image,
        x=card.symbol_box.x,
        y=card.symbol_box.y,
        w=card.symbol_box.width,
        h=card.symbol_box.height,
        keep_aspect_ratio=True,
    )
    _draw_digit(
        pdf,
        handout.digit,
        card.digit_box.x,
        card.digit_box.y,
        card.digit_box.width,
        card.digit_baseline_y,
    )


def _write_pdf(pdf: FPDF, destination: str | Path | BinaryIO) -> str | Path | BinaryIO:
    if hasattr(destination, "write"):
        pdf.output(destination)  # type: ignore[arg-type]
    else:
        pdf.output(str(destination))
    return destination


def render_lock_tags_pdf(
    destination: str | Path | BinaryIO,
    locks: Iterable[Any],
    *,
    plan: LockTagsPlan | None = None,
) -> str | Path | BinaryIO:
    """Render exactly thirty lock tags as ten landscape A4 pages."""

    records = tuple(_normalize_lock(lock) for lock in locks)
    if len(records) != 30:
        raise ValueError("lock-tags.pdf requires exactly thirty locks")
    layout = make_lock_tags_plan() if plan is None else plan
    _validate_lock_plan(layout)

    pdf = _prepare_pdf(layout.pages[0].size.width, layout.pages[0].size.height, "Birthday lock tags")
    for page in layout.pages:
        _add_page(pdf)
        for unit in page.units:
            _draw_lock_unit(pdf, unit, records[unit.index])
    return _write_pdf(pdf, destination)


def render_symbol_handouts_pdf(
    destination: str | Path | BinaryIO,
    cards: Iterable[Any],
    *,
    plan: SymbolHandoutsPlan | None = None,
) -> str | Path | BinaryIO:
    """Render exactly thirty symbol handout cards as three portrait A4 pages."""

    records = tuple(_normalize_handout(card) for card in cards)
    if len(records) != 30:
        raise ValueError("symbol-handouts.pdf requires exactly thirty cards")
    layout = make_symbol_handouts_plan() if plan is None else plan
    _validate_handout_plan(layout)

    pdf = _prepare_pdf(
        layout.pages[0].size.width,
        layout.pages[0].size.height,
        "Birthday symbol handouts",
    )
    for page in layout.pages:
        _add_page(pdf)
        for card in page.cards:
            _draw_handout_card(pdf, card, records[card.index])
    return _write_pdf(pdf, destination)


# Explicit names are useful to callers that prefer "write" over "render".
write_lock_tags_pdf = render_lock_tags_pdf
write_symbol_handouts_pdf = render_symbol_handouts_pdf
