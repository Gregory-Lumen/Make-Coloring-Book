"""Parse a coloring-book markdown spec into dataclasses."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Character:
    name: str
    description: str


@dataclass
class Page:
    number: int
    scene: str
    characters: list[str]
    size: str = "portrait"


SIZE_MAP = {
    "portrait": "1024x1536",
    "landscape": "1536x1024",
    "square": "1024x1024",
}

VALID_SIZES = set(SIZE_MAP)


@dataclass
class ColoringBook:
    style: str
    characters: list[Character]
    pages: list[Page]

    def character_map(self) -> dict[str, Character]:
        return {c.name: c for c in self.characters}

    def resolve_size(self, page: Page) -> str:
        return SIZE_MAP[page.size]


_CHAR_REF = re.compile(r"\[([^\]]+)\]")
_PAGE_HEADING = re.compile(
    r"^###\s+Page(?:\s+(\d+))?(?:\s*\((\w+)\))?\s*$", re.IGNORECASE
)


def parse_spec(text: str) -> ColoringBook:
    style = ""
    characters: list[Character] = []
    pages: list[Page] = []

    section: str | None = None
    current_page_heading: re.Match | None = None
    page_lines: list[str] = []
    auto_page_number = 0

    def _flush_page():
        nonlocal current_page_heading, page_lines, auto_page_number
        if current_page_heading is None:
            return
        explicit_num = current_page_heading.group(1)
        if explicit_num is not None:
            auto_page_number = int(explicit_num)
        else:
            auto_page_number += 1
        number = auto_page_number
        size_hint = (current_page_heading.group(2) or "portrait").lower()
        if size_hint not in VALID_SIZES:
            raise ValueError(
                f"Page {number}: unknown size '{size_hint}'. "
                f"Valid: {', '.join(sorted(VALID_SIZES))}"
            )
        scene = "\n".join(page_lines).strip()
        # Deduplicate character references while preserving order
        seen: set[str] = set()
        char_names: list[str] = []
        for name in _CHAR_REF.findall(scene):
            if name not in seen:
                seen.add(name)
                char_names.append(name)
        pages.append(Page(number=number, scene=scene, characters=char_names, size=size_hint))
        current_page_heading = None
        page_lines = []

    for raw_line in text.splitlines():
        line = raw_line.strip()

        if line.lower().startswith("## style"):
            _flush_page()
            section = "style"
            continue
        if line.lower().startswith("## characters"):
            _flush_page()
            section = "characters"
            continue
        if line.lower().startswith("## pages"):
            _flush_page()
            section = "pages"
            continue

        page_match = _PAGE_HEADING.match(line)
        if page_match:
            _flush_page()
            section = "pages"
            current_page_heading = page_match
            continue

        if section == "style":
            if line:
                style = (style + " " + line).strip() if style else line
        elif section == "characters":
            if ":" in line and line:
                name, desc = line.split(":", 1)
                desc = desc.strip().strip('"').strip("'")
                characters.append(Character(name=name.strip(), description=desc))
        elif section == "pages" and current_page_heading:
            page_lines.append(raw_line)

    _flush_page()

    known = {c.name for c in characters}
    for page in pages:
        for name in page.characters:
            if name not in known:
                raise ValueError(
                    f"Page {page.number}: unknown character '{name}'. "
                    f"Known: {', '.join(sorted(known))}"
                )

    return ColoringBook(style=style, characters=characters, pages=pages)
